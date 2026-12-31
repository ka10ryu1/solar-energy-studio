"""計測値の取り込みと読み出しのテスト。値はすべて架空。"""

import logging
import sqlite3
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from storage_helpers import Row, import_data, jst, reading, to_rows

from solar_energy_studio.models import InvalidDataError, Item, SourceKind, Wh
from solar_energy_studio.storage.database import open_database
from solar_energy_studio.storage.imports import ImportData, ImportPlan, plan_import, save_import
from solar_energy_studio.storage.readings import (
    StoredChange,
    find_source,
    list_imports,
    read_changes,
    read_readings,
)

DAY = (jst("2030/01/01 00:00"), jst("2030/01/02 00:00"))
ACTUAL = SourceKind.ACTUAL
SHA256 = "0123456789abcdef" * 4


@pytest.fixture
def conn(tmp_path: Path) -> Generator[sqlite3.Connection]:
    with open_database(tmp_path / "solar-energy.sqlite3") as conn:
        yield conn


def stored_rows(conn: sqlite3.Connection, kind: SourceKind = ACTUAL) -> list[Row]:
    return to_rows(read_readings(conn, kind, *DAY))


def counts(plan: ImportPlan) -> tuple[int, int, int]:
    return plan.added_rows, plan.changed_values, plan.kept_values


def dump(conn: sqlite3.Connection) -> list[str]:
    return list(conn.iterdump())


def test_stored_values_are_read_back(conn: sqlite3.Connection) -> None:
    rows: list[Row] = [
        ("2030/01/01 10:00", 3000, 500, 1000, 0),
        # 欠損（None）と 0 を区別する
        ("2030/01/01 11:00", None, 0, None, 100),
        ("2030/01/01 12:00", None, None, None, None),
    ]

    # 取り込む順序は問わず、時刻の順に読み出す
    assert counts(save_import(conn, import_data(*reversed(rows)))) == (3, 0, 0)

    stored = read_readings(conn, ACTUAL, *DAY)
    assert to_rows(stored) == rows
    assert [r.import_id for r in stored] == [1, 1, 1]
    assert stored[0].start_at.utcoffset() == timedelta(hours=9)


def test_start_is_stored_as_utc_seconds(conn: sqlite3.Connection) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 2, 3, 4)))

    # 日本時間 2030-01-01 10:00 = UTC 01:00
    assert conn.execute("SELECT * FROM readings").fetchall() == [(1, 1893459600, 1, 2, 3, 4, 1)]


def test_import_is_recorded(conn: sqlite3.Connection) -> None:
    before = datetime.now(UTC).replace(microsecond=0)
    save_import(
        conn,
        ImportData(
            ACTUAL,
            60,
            "test",
            (reading(("2030/01/01 10:00", 3000, 500, None, 0)), reading(("2030/01/01 11:00", 3200, 600, None, 0))),
            file_name="架空.csv",
            file_sha256=SHA256,
            file_modified_at=datetime(2030, 1, 2, 3, 4, 5, 999999, tzinfo=UTC),
        ),
    )
    save_import(conn, import_data(("2030/01/01 11:00", 3100, None, 0, 0), ("2030/01/01 12:00", 1, 1, 1, 1)))

    first, second = list_imports(conn, ACTUAL)
    assert before <= first.imported_at <= second.imported_at <= datetime.now(UTC)
    assert (first.id, first.format, first.file_name, first.file_sha256) == (1, "test", "架空.csv", SHA256)
    assert first.file_modified_at == datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert (first.row_count, first.added_rows, first.changed_values, first.kept_values) == (2, 2, 0, 0)
    assert (second.id, second.file_name, second.file_sha256, second.file_modified_at) == (2, None, None, None)
    assert (second.row_count, second.added_rows, second.changed_values, second.kept_values) == (2, 1, 2, 1)
    assert list_imports(conn, SourceKind.DEMO) == []


def test_reimport_follows_rules_in_architecture_document(conn: sqlite3.Connection) -> None:
    # docs/architecture.md の「保存結果の例」
    ten: Row = ("2030/01/01 10:00", 3000, 0, 0, 0)

    def save(start_at: str, generation: int | None) -> tuple[int, int, int]:
        return counts(save_import(conn, import_data((start_at, generation, 0, 0, 0))))

    assert counts(save_import(conn, import_data(ten, ("2030/01/01 11:00", 3200, 0, 0, 0)))) == (2, 0, 0)
    overlap = import_data(("2030/01/01 11:00", 3200, 0, 0, 0), ("2030/01/01 12:00", 0, 0, 0, 0))
    assert counts(save_import(conn, overlap)) == (1, 0, 0)
    assert save("2030/01/01 11:00", 3100) == (0, 1, 0)
    assert save("2030/01/01 11:00", 3100) == (0, 0, 0)
    assert save("2030/01/01 11:00", None) == (0, 0, 1)
    assert save("2030/01/01 13:00", None) == (1, 0, 0)
    assert save("2030/01/01 13:00", None) == (0, 0, 0)
    assert save("2030/01/01 13:00", 700) == (0, 1, 0)

    assert stored_rows(conn) == [
        ten,
        ("2030/01/01 11:00", 3100, 0, 0, 0),
        ("2030/01/01 12:00", 0, 0, 0, 0),
        ("2030/01/01 13:00", 700, 0, 0, 0),
    ]
    assert read_changes(conn, ACTUAL, *DAY) == [
        StoredChange(jst("2030/01/01 11:00"), Item.GENERATION, Wh(3200), Wh(3100), 3),
        StoredChange(jst("2030/01/01 13:00"), Item.GENERATION, None, Wh(700), 8),
    ]


def test_each_item_is_updated_independently(conn: sqlite3.Connection) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 2, 3, None), ("2030/01/01 11:00", 5, 6, 7, 8)))

    # 0 への修正は、空欄とは違い、値の変更として扱う
    plan = save_import(conn, import_data(("2030/01/01 10:00", None, 20, 0, 40), ("2030/01/01 11:00", 5, 6, 7, 8)))

    assert counts(plan) == (0, 3, 1)
    assert stored_rows(conn) == [("2030/01/01 10:00", 1, 20, 0, 40), ("2030/01/01 11:00", 5, 6, 7, 8)]
    assert [(c.item, c.old_wh, c.new_wh) for c in read_changes(conn, ACTUAL, *DAY)] == [
        ("consumption", 2, 20),
        ("sell", 3, 0),
        ("buy", None, 40),
    ]
    # 行を最初に加えた取り込みは変わらない
    assert [r.import_id for r in read_readings(conn, ACTUAL, *DAY)] == [1, 1]


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        ((None, 20, 30, 40), (1, 20, 30, 40)),
        ((10, None, 30, 40), (10, 2, 30, 40)),
        ((10, 20, None, 40), (10, 20, 3, 40)),
        ((10, 20, 30, None), (10, 20, 30, 4)),
    ],
)
def test_blank_item_is_kept_when_other_items_change(
    conn: sqlite3.Connection,
    new: tuple[int | None, int | None, int | None, int | None],
    expected: tuple[int, int, int, int],
) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 2, 3, 4)))

    assert counts(save_import(conn, import_data(("2030/01/01 10:00", *new)))) == (0, 3, 1)
    assert stored_rows(conn) == [("2030/01/01 10:00", *expected)]


def test_repeated_import_does_not_change_result(conn: sqlite3.Connection) -> None:
    data = import_data(("2030/01/01 10:00", 3000, 500, None, 0), ("2030/01/01 11:00", 0, 600, 0, 0))
    save_import(conn, data)
    before = read_readings(conn, ACTUAL, *DAY)

    for _ in range(3):
        assert counts(save_import(conn, data)) == (0, 0, 0)

    assert read_readings(conn, ACTUAL, *DAY) == before
    assert read_changes(conn, ACTUAL, *DAY) == []


def test_plan_shows_changes_without_writing(conn: sqlite3.Connection) -> None:
    first = import_data(("2030/01/01 10:00", 3000, 500, 0, 0))

    # 計測元がまだない、最初の取り込みでも計算できる
    assert counts(plan_import(conn, first)) == (1, 0, 0)
    assert find_source(conn, ACTUAL) is None

    save_import(conn, first)
    before = dump(conn)
    data = import_data(("2030/01/01 10:00", 3100, None, 0, 0), ("2030/01/01 11:00", 1, 1, 1, 1))
    plan = plan_import(conn, data)

    assert counts(plan) == (1, 1, 1)
    assert dump(conn) == before
    assert save_import(conn, data) == plan


def test_save_recalculates_changes_made_after_plan(conn: sqlite3.Connection) -> None:
    data = import_data(("2030/01/01 10:00", 3000, 500, 0, 0))
    assert counts(plan_import(conn, data)) == (1, 0, 0)

    save_import(conn, import_data(("2030/01/01 10:00", 2000, 500, 0, 0)))

    assert counts(save_import(conn, data)) == (0, 1, 0)


def test_actual_and_demo_are_separated(conn: sqlite3.Connection) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 1, 1, 1)))
    demo = import_data(("2030/01/01 10:00", 9, 9, 9, 9), kind=SourceKind.DEMO, interval_minutes=30)

    assert counts(save_import(conn, demo)) == (1, 0, 0)
    save_import(conn, import_data(("2030/01/01 11:00", 2, 2, 2, 2)))
    save_import(conn, import_data(("2030/01/01 10:00", 8, 9, 9, 9), kind=SourceKind.DEMO, interval_minutes=30))

    assert stored_rows(conn) == [("2030/01/01 10:00", 1, 1, 1, 1), ("2030/01/01 11:00", 2, 2, 2, 2)]
    assert stored_rows(conn, SourceKind.DEMO) == [("2030/01/01 10:00", 8, 9, 9, 9)]
    assert read_changes(conn, ACTUAL, *DAY) == []
    assert len(read_changes(conn, SourceKind.DEMO, *DAY)) == 1
    sources = [find_source(conn, kind) for kind in SourceKind]
    assert [(s.kind, s.name, s.interval_minutes) for s in sources if s] == [
        ("actual", "実データ", 60),
        ("demo", "架空データ", 30),
    ]


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        # 日・月・年の境目。始まりを含み、終わりを含まない
        ("2029/12/31 00:00", "2030/01/01 00:00", [2]),
        ("2030/01/01 00:00", "2030/01/02 00:00", [3, 4]),
        ("2029/12/01 00:00", "2030/01/01 00:00", [1, 2]),
        ("2030/01/01 00:00", "2031/01/01 00:00", [3, 4, 5]),
        ("2030/01/01 23:00", "2030/01/01 23:01", [4]),
        ("2030/01/01 23:01", "2030/01/02 00:00", []),
        ("2030/01/01 00:00", "2030/01/01 00:00", []),
        ("2031/01/01 00:00", "2032/01/01 00:00", []),
    ],
)
def test_period_includes_start_and_excludes_end(
    conn: sqlite3.Connection, start: str, end: str, expected: list[int]
) -> None:
    starts = ["2029/12/30 23:00", "2029/12/31 23:00", "2030/01/01 00:00", "2030/01/01 23:00", "2030/01/02 00:00"]
    save_import(conn, import_data(*((start_at, i, 0, 0, 0) for i, start_at in enumerate(starts, start=1))))
    save_import(conn, import_data(*((start_at, i, 1, 0, 0) for i, start_at in enumerate(starts, start=1))))

    assert [r.generation_wh for r in read_readings(conn, ACTUAL, jst(start), jst(end))] == expected
    changes = read_changes(conn, ACTUAL, jst(start), jst(end))
    assert [starts.index(f"{c.start_at:%Y/%m/%d %H:%M}") + 1 for c in changes] == expected


def test_period_can_be_given_in_other_timezone_and_fraction_of_second(conn: sqlite3.Connection) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 0, 0, 0)))
    start = datetime(2030, 1, 1, 1, tzinfo=UTC)
    fraction = timedelta(milliseconds=500)

    assert len(read_readings(conn, ACTUAL, start, start + fraction)) == 1
    assert read_readings(conn, ACTUAL, start + fraction, start + timedelta(hours=1)) == []


def test_database_without_data_returns_nothing(conn: sqlite3.Connection) -> None:
    assert read_readings(conn, ACTUAL, *DAY) == []
    assert read_changes(conn, ACTUAL, *DAY) == []
    assert list_imports(conn, ACTUAL) == []


def test_import_without_rows_is_recorded(conn: sqlite3.Connection) -> None:
    assert counts(save_import(conn, import_data())) == (0, 0, 0)
    assert [record.row_count for record in list_imports(conn, ACTUAL)] == [0]


@pytest.mark.parametrize(
    "period",
    [
        (DAY[0].replace(tzinfo=None), DAY[1]),
        (DAY[0], DAY[1].replace(tzinfo=None)),
        (DAY[1], DAY[0]),
    ],
)
def test_invalid_period_is_rejected(conn: sqlite3.Connection, period: tuple[datetime, datetime]) -> None:
    with pytest.raises(ValueError, match="期間"):
        read_readings(conn, ACTUAL, *period)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"interval_minutes": 0}, "60 を割り切る"),
        ({"interval_minutes": -60}, "60 を割り切る"),
        ({"interval_minutes": 45}, "60 を割り切る"),
        ({"interval_minutes": 120}, "60 を割り切る"),
        ({"interval_minutes": 60.0}, "60 を割り切る"),
        ({"interval_minutes": True}, "60 を割り切る"),
        ({"readings": (reading(("2030/01/01 10:30", 1, 1, 1, 1)),)}, "倍数"),
        ({"readings": (reading(("2030/01/01 10:00", 1, 1, 1, 1)), reading(("2030/01/01 11:01", 1, 1, 1, 1)))}, "倍数"),
        ({"readings": (reading(("2030/01/01 10:00", 1, 1, 1, 1)), reading(("2030/01/01 10:00", 1, 1, 1, 1)))}, "同じ"),
        ({"file_name": "folder/a.csv"}, "ファイル名"),
        ({"file_name": "C:\\folder\\a.csv"}, "ファイル名"),
        ({"file_sha256": SHA256.upper()}, "SHA-256"),
        ({"file_sha256": SHA256[:-1]}, "SHA-256"),
        ({"file_modified_at": DAY[0].replace(tzinfo=None)}, "更新日時"),
    ],
)
def test_invalid_import_is_rejected(changes: dict[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {"source_kind": ACTUAL, "interval_minutes": 60, "format": "test", "readings": ()}

    with pytest.raises(InvalidDataError, match=message) as error:
        ImportData(**(arguments | changes))

    assert "folder" not in str(error.value)


def test_start_with_fraction_of_second_is_rejected() -> None:
    row = reading(("2030/01/01 10:00", 1, 1, 1, 1))
    shifted = type(row)(row.start_at + timedelta(microseconds=1), None, None, None, None)

    with pytest.raises(InvalidDataError, match="倍数"):
        ImportData(ACTUAL, 60, "test", (shifted,))


def test_different_interval_is_rejected_without_writing(conn: sqlite3.Connection) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 1, 1, 1), interval_minutes=30))
    before = dump(conn)
    data = import_data(("2030/01/01 10:00", 2, 2, 2, 2), ("2030/01/01 11:00", 2, 2, 2, 2))

    with pytest.raises(InvalidDataError, match="区間の長さ"):
        plan_import(conn, data)

    with pytest.raises(InvalidDataError, match="区間の長さ"):
        save_import(conn, data)

    assert dump(conn) == before


@pytest.mark.parametrize("kind", list(SourceKind))
def test_interval_is_fixed_by_first_reading_not_by_empty_import(conn: sqlite3.Connection, kind: SourceKind) -> None:
    hourly = import_data(("2030/01/01 10:00", None, None, None, None), kind=kind)
    save_import(conn, import_data(kind=kind, interval_minutes=30))

    assert counts(plan_import(conn, hourly)) == (1, 0, 0)
    assert counts(save_import(conn, hourly)) == (1, 0, 0)

    source = find_source(conn, kind)
    assert source is not None
    assert source.interval_minutes == 60
    # 欠損だけの行でも、区間が決まった後は変えられない。0 件の取り込みも同じ
    for data in (
        import_data(("2030/01/01 11:00", 1, 1, 1, 1), kind=kind, interval_minutes=30),
        import_data(kind=kind, interval_minutes=30),
    ):
        with pytest.raises(InvalidDataError, match="区間の長さ"):
            save_import(conn, data)

    assert find_source(conn, kind) == source


def test_nothing_is_saved_when_import_fails_midway(conn: sqlite3.Connection) -> None:
    save_import(conn, import_data(("2030/01/01 10:00", 1, 1, 1, 1)))
    # 履歴の書き込み（最後の段階）で失敗させる
    conn.execute(
        "CREATE TRIGGER fail BEFORE INSERT ON reading_changes BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
    )
    before = dump(conn)

    with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
        save_import(conn, import_data(("2030/01/01 10:00", 2, 1, 1, 1), ("2030/01/01 11:00", 2, 2, 2, 2)))

    assert dump(conn) == before


def test_log_contains_only_counts(conn: sqlite3.Connection, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    data = ImportData(ACTUAL, 60, "test", (reading(("2030/01/01 10:00", 98765, 1, 1, 1)),), file_name="架空.csv")

    save_import(conn, data)

    assert caplog.messages == ["import saved: rows=1 added=1 changed=0 kept=0"]
