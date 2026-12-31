import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from storage_helpers import import_data, jst

from solar_energy_studio.loading import describe_failure, start_loading
from solar_energy_studio.models import EstimatedItem, Item, SourceKind
from solar_energy_studio.storage import database
from solar_energy_studio.storage.database import StorageError, open_database
from solar_energy_studio.storage.imports import save_import
from solar_energy_studio.storage.readings import find_source, list_imports, read_readings

LAST_DAY = date(2030, 6, 30)
TIMEOUT = 30


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "new" / "test.sqlite3"


def test_demo_data_is_created_on_first_start(path: Path) -> None:
    data = start_loading(path, LAST_DAY).result(TIMEOUT)

    assert data.period is not None
    assert (data.period.start, data.period.end) == (jst("2027/07/01 00:00"), jst("2030/07/01 00:00"))
    for item in (*Item, *EstimatedItem):
        assert data.total(item, data.period).total_wh


def test_later_starts_do_not_add_anything(path: Path) -> None:
    first = start_loading(path, LAST_DAY).result(TIMEOUT)

    # 日が進んでも、作り足したり作り直したりしない
    second = start_loading(path, date(2030, 7, 15)).result(TIMEOUT)

    assert second.period == first.period
    with open_database(path) as conn:
        assert len(list_imports(conn, SourceKind.DEMO)) == 1


def test_demo_data_is_not_mixed_with_actual_data(path: Path) -> None:
    with open_database(path) as conn:
        save_import(conn, import_data(("2031/01/01 10:00", 3000, 500, 1000, 0)))

    data = start_loading(path, LAST_DAY).result(TIMEOUT)

    assert data.period is not None
    assert data.period.end == jst("2030/07/01 00:00")
    with open_database(path) as conn:
        assert len(read_readings(conn, SourceKind.ACTUAL, jst("2020/01/01 00:00"), jst("2040/01/01 00:00"))) == 1


def test_database_is_opened_only_once(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Path] = []
    prepare = database._prepare

    def record(conn: sqlite3.Connection, database_path: Path) -> None:
        opened.append(database_path)
        prepare(conn, database_path)

    monkeypatch.setattr(database, "_prepare", record)

    start_loading(path, LAST_DAY).result(TIMEOUT)

    assert opened == [path]


def test_failure_to_open_is_raised_immediately(path: Path) -> None:
    path.parent.mkdir()
    path.write_text("SQLite のファイルではない", encoding="utf-8")

    with pytest.raises(StorageError):
        start_loading(path, LAST_DAY)


@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        ("PRAGMA max_page_count = 20", "データの保存先の空き容量が足りません"),
        ("PRAGMA query_only = ON", "DB に書き込めません"),
        ("DROP TABLE readings", "DB を読み書きできませんでした"),
    ],
)
def test_failure_after_opening_is_in_result(
    path: Path, monkeypatch: pytest.MonkeyPatch, statement: str, reason: str
) -> None:
    @contextmanager
    def open_limited(database_path: Path) -> Generator[sqlite3.Connection]:
        with open_database(database_path) as conn:
            conn.execute(statement)
            yield conn

    monkeypatch.setattr("solar_energy_studio.loading.open_database", open_limited)

    error = start_loading(path, LAST_DAY).exception(TIMEOUT)

    assert isinstance(error, StorageError)
    assert describe_failure(error).startswith(reason)
    # 保存は途中で止まっても、すべて取り消される
    with open_database(path) as conn:
        assert find_source(conn, SourceKind.DEMO) is None


def test_unexpected_failure_is_described_without_details() -> None:
    assert describe_failure(OSError("/home/someone/secret")) == "想定外のエラーが起きました（OSError）"
