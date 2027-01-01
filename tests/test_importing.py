"""ファイルの確認から保存までと、書き出しのテスト。値はすべて架空。"""

import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from csv_helpers import manufacturer_file
from storage_helpers import Row, import_data, jst, reading, to_rows

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.csv_files.content import CsvError
from solar_energy_studio.csv_files.standard import write_readings
from solar_energy_studio.importing import CheckedFile, check_file
from solar_energy_studio.loading import start_loading
from solar_energy_studio.models import InvalidDataError, Item, SourceKind
from solar_energy_studio.storage.database import StorageError, open_database
from solar_energy_studio.storage.imports import Caution, ImportPlan, ReviewChangedError, save_import
from solar_energy_studio.storage.readings import list_imports
from solar_energy_studio.store import EnergyStore, ReloadError, load_data

ACTUAL = SourceKind.ACTUAL
TIMES = {
    "old": jst("2030/02/01 10:00"),
    "same": jst("2030/02/01 10:01"),
    "new": jst("2030/02/01 10:02"),
    "unknown": None,
}
BASE: list[Row] = [
    ("2030/01/01 10:00", 3000, 500, 1000, 0),
    ("2030/01/01 11:00", None, 600, None, 0),
]


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "test.sqlite3"


@pytest.fixture
def store(path: Path) -> EnergyStore:
    return EnergyStore(path, {})


def file_of(*rows: Row, kind: SourceKind = ACTUAL) -> bytes:
    return write_readings(kind, 60, [reading(row) for row in rows])


def check(store: EnergyStore, content: bytes, modified_at: datetime | None = None) -> CheckedFile:
    return check_file(store, content, "架空.csv", modified_at)


def save(store: EnergyStore, content: bytes, modified_at: datetime | None = None) -> ImportPlan:
    checked = check(store, content, modified_at)
    return store.save(checked.data, checked.review)


def counts(plan: ImportPlan) -> tuple[int, int, int, int]:
    return plan.added_rows, plan.overwritten_values, plan.changed_values, plan.kept_values


def dump(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.iterdump())


@pytest.mark.parametrize("interval_minutes", [60, 30])
def test_written_readings_are_restored_in_empty_database(tmp_path: Path, interval_minutes: int) -> None:
    rows: list[Row] = [
        ("2030/01/01 10:00", 3000, 0, 1234, None),
        # 行がない区間（11:00）、値がすべて欠損の行、0.01 kWh より細かい値を含む
        ("2030/01/01 12:00", None, None, None, None),
        ("2030/12/31 23:00", 1, 9223372036854775807, 0, 10),
    ]
    stores = [EnergyStore(tmp_path / name, {}) for name in ("from.sqlite3", "to.sqlite3")]
    with open_database(tmp_path / "from.sqlite3") as conn:
        save_import(conn, import_data(*rows, interval_minutes=interval_minutes))

    content = write_readings(ACTUAL, interval_minutes, stores[0].read_all(ACTUAL))
    save(stores[1], content)

    assert to_rows(stores[1].read_all(ACTUAL)) == rows
    assert stores[1].sources[ACTUAL].data.interval == timedelta(minutes=interval_minutes)
    # もう一度書き出しても、同じファイルになる
    assert write_readings(ACTUAL, interval_minutes, stores[1].read_all(ACTUAL)) == content


def test_check_does_not_change_database(store: EnergyStore, path: Path) -> None:
    save(store, file_of(*BASE))
    before = dump(path)

    checked = check(store, file_of(("2030/01/01 10:00", 1, 1, 1, 1), ("2030/01/01 12:00", 1, 1, 1, 1)))

    assert counts(checked.review.plan) == (1, 4, 4, 0)
    assert dump(path) == before


def test_same_file_twice_is_not_counted_twice(store: EnergyStore) -> None:
    assert counts(save(store, file_of(*BASE), TIMES["same"])) == (2, 0, 0, 0)

    again = check(store, file_of(*BASE), TIMES["same"])
    assert again.review.cautions == {Caution.SAME_FILE}
    assert counts(store.save(again.data, again.review)) == (0, 0, 0, 0)

    source = store.sources[ACTUAL]
    assert source.data.total(Item.CONSUMPTION, source.period).total_wh == 1100


NIGHT = "2030/01/01 20:00,0.00,0.80,0.00,0.10"


def test_manufacturer_files_are_imported_without_double_counting(store: EnergyStore, path: Path) -> None:
    first = manufacturer_file("2030/01/01 10:00,3.00,0.50,1.00,0.00", "2030/01/01 11:00,3.20,0.60,2.60,0.00", NIGHT)
    # 11:00 と 20:00 が重なり、11:00 の発電だけが直っている
    second = manufacturer_file(NIGHT, "2030/01/01 21:00,0.00,,0.00,0.10", "2030/01/01 11:00,3.10,0.60,2.60,0.00")
    assert counts(save(store, first, TIMES["old"])) == (3, 0, 0, 0)
    assert counts(save(store, second, TIMES["new"])) == (1, 1, 1, 0)

    assert to_rows(store.read_all(ACTUAL)) == [
        ("2030/01/01 10:00", 3000, 500, 1000, 0),
        ("2030/01/01 11:00", 3100, 600, 2600, 0),
        ("2030/01/01 20:00", 0, 800, 0, 100),
        ("2030/01/01 21:00", 0, None, 0, 100),
    ]
    source = store.sources[ACTUAL]
    # 欠損は、行の抜けた 8 時間と、空欄の 1 時間
    consumption = source.data.total(Item.CONSUMPTION, source.period)
    assert (consumption.total_wh, consumption.missing_intervals) == (1900, 9)
    assert list(store.sources) == [ACTUAL]

    # 古いファイルを取り込み直すと、値が戻ることを知らせる
    assert check(store, first, TIMES["old"]).review.cautions == {Caution.SAME_FILE, Caution.OLDER_FILE}
    with open_database(path) as conn:
        assert [record.format for record in list_imports(conn, ACTUAL)] == ["manufacturer"] * 2


@pytest.mark.parametrize("is_manufacturer_first", [True, False])
def test_same_hours_in_both_formats_are_not_counted_twice(store: EnergyStore, is_manufacturer_first: bool) -> None:
    files = [
        manufacturer_file("2030/01/01 10:00,3.00,0.50,1.00,0.00", "2030/01/01 11:00,,0.60,,0.00"),
        file_of(*BASE),
    ]
    first, second = files if is_manufacturer_first else reversed(files)

    assert counts(save(store, first)) == (2, 0, 0, 0)
    assert counts(save(store, second)) == (0, 0, 0, 0)

    assert to_rows(store.read_all(ACTUAL)) == BASE


def test_manufacturer_file_is_not_mixed_with_half_hourly_data(store: EnergyStore, path: Path) -> None:
    save(store, write_readings(ACTUAL, 30, [reading(row) for row in BASE]))
    before = dump(path)

    with pytest.raises(InvalidDataError, match="区間の長さ"):
        check(store, manufacturer_file(NIGHT))

    assert dump(path) == before


def test_saved_data_replaces_loaded_data_of_same_kind_only(store: EnergyStore) -> None:
    save(store, file_of(*BASE, kind=SourceKind.DEMO))
    demo = store.sources[SourceKind.DEMO]

    save(store, file_of(("2030/01/01 10:00", 1, None, None, None)))

    assert list(store.sources) == [ACTUAL, SourceKind.DEMO]
    assert store.sources[SourceKind.DEMO] == demo
    actual = store.sources[ACTUAL]
    assert actual.data.total(Item.GENERATION, actual.period).total_wh == 1


def test_file_information_is_recorded(store: EnergyStore, path: Path) -> None:
    save(store, file_of(*BASE), TIMES["old"])

    with open_database(path) as conn:
        (record,) = list_imports(conn, ACTUAL)

    assert (record.format, record.file_name, record.file_modified_at) == ("standard", "架空.csv", TIMES["old"])
    assert record.file_sha256 is not None


OVERWRITE: Row = ("2030/01/01 10:00", 3100, 500, 1000, 0)
FILL: Row = ("2030/01/01 11:00", 700, 600, None, 0)
ADD: Row = ("2029/01/01 10:00", 1, 1, 1, 1)
KEEP: Row = ("2030/01/01 10:00", None, 500, 1000, 0)


@pytest.mark.parametrize(
    ("previous", "modified", "expected"),
    [
        ("same", "old", {Caution.OLDER_FILE}),
        ("same", "same", set()),
        ("same", "new", set()),
        ("same", "unknown", {Caution.UNKNOWN_AGE}),
        ("unknown", "new", {Caution.UNKNOWN_AGE}),
        ("unknown", "unknown", {Caution.UNKNOWN_AGE}),
    ],
)
@pytest.mark.parametrize("row", [OVERWRITE, FILL, ADD, KEEP, BASE[0]])
def test_age_is_warned_only_when_values_change(
    store: EnergyStore, previous: str, modified: str, expected: set[Caution], row: Row
) -> None:
    save(store, file_of(*BASE), TIMES[previous])

    cautions = check(store, file_of(row), TIMES[modified]).review.cautions

    assert cautions == (expected if row is OVERWRITE else set())


@pytest.mark.parametrize(
    ("previous", "same", "new"),
    [
        (("new", "old"), {Caution.OLDER_FILE}, set()),
        # 更新日時の分からないファイルが混ざると、最も新しいファイルとは言い切れない
        (("new", "old", "unknown"), {Caution.OLDER_FILE}, {Caution.UNKNOWN_AGE}),
        (("unknown", "new", "old"), {Caution.OLDER_FILE}, {Caution.UNKNOWN_AGE}),
    ],
)
def test_age_is_compared_with_all_imported_files(
    store: EnergyStore, previous: tuple[str, ...], same: set[Caution], new: set[Caution]
) -> None:
    for number, modified in enumerate(previous):
        save(store, file_of((f"2030/01/0{number + 1} 10:00", 1, 1, 1, 1)), TIMES[modified])

    changed = file_of(("2030/01/01 10:00", 2, 1, 1, 1))
    assert check(store, changed, TIMES["same"]).review.cautions == same
    assert check(store, changed, TIMES["new"]).review.cautions == new


def test_old_value_is_not_restored_silently_after_file_of_unknown_age(store: EnergyStore) -> None:
    first, fixed = file_of(*BASE), file_of(OVERWRITE)
    save(store, first, TIMES["old"])
    save(store, fixed, TIMES["unknown"])

    # 古い値を持つ別のファイルと、最初のファイルの選び直し
    other = file_of(*BASE, ADD)
    assert check(store, other, TIMES["new"]).review.cautions == {Caution.UNKNOWN_AGE}
    assert check(store, first, TIMES["old"]).review.cautions == {Caution.SAME_FILE, Caution.UNKNOWN_AGE}


def test_generated_demo_data_is_not_compared(path: Path) -> None:
    """アプリが作った架空データは、ファイルの取り込みではないため、更新日時が不明なファイルとして扱わない。"""
    store = start_loading(path, date(2030, 1, 1)).result(timeout=30)
    changed = file_of(("2030/01/01 10:00", 1, 1, 1, 1), kind=SourceKind.DEMO)

    assert check(store, changed, TIMES["same"]).review.plan.overwritten_values > 0
    assert check(store, changed, TIMES["same"]).review.cautions == set()
    assert check(store, changed, TIMES["unknown"]).review.cautions == {Caution.UNKNOWN_AGE}

    save(store, file_of(("2031/01/01 10:00", 1, 1, 1, 1), kind=SourceKind.DEMO), TIMES["same"])
    assert check(store, changed, TIMES["old"]).review.cautions == {Caution.OLDER_FILE}
    assert check(store, changed, TIMES["new"]).review.cautions == set()


def test_fraction_of_second_does_not_make_file_older(store: EnergyStore) -> None:
    """保存する更新日時は秒までなので、同じ秒の中の違いは区別しない。"""
    time = TIMES["same"]
    assert time is not None
    save(store, file_of(*BASE), time + timedelta(milliseconds=900))

    assert check(store, file_of(OVERWRITE), time + timedelta(milliseconds=100)).review.cautions == set()


def test_other_kind_of_data_is_not_compared(store: EnergyStore) -> None:
    save(store, file_of(*BASE, kind=SourceKind.DEMO), TIMES["new"])

    checked = check(store, file_of(*BASE), TIMES["old"])

    assert checked.review.cautions == set()
    assert counts(checked.review.plan) == (2, 0, 0, 0)


def test_missing_last_newline_is_reported(store: EnergyStore) -> None:
    assert check(store, file_of(*BASE).removesuffix(b"\r\n")).may_be_cut
    assert not check(store, file_of(*BASE)).may_be_cut


@pytest.mark.parametrize(
    ("other", "modified", "caution"),
    [
        # 確認した後に、値が重なるファイルが取り込まれた
        (("2030/01/01 12:00", 9, 9, 9, 9), TIMES["old"], None),
        # 変わる値は同じでも、より新しいファイルが取り込まれて、警告の条件を満たした
        (("2030/01/05 12:00", 9, 9, 9, 9), TIMES["new"], Caution.OLDER_FILE),
    ],
)
def test_change_after_confirmation_stops_saving(
    store: EnergyStore, path: Path, other: Row, modified: datetime, caution: Caution | None
) -> None:
    save(store, file_of(*BASE), TIMES["old"])
    checked = check(store, file_of(OVERWRITE, ("2030/01/01 12:00", 1, 1, 1, 1)), TIMES["same"])
    assert checked.review.cautions == set()
    save(store, file_of(other), modified)
    before = dump(path)

    with pytest.raises(ReviewChangedError) as raised:
        store.save(checked.data, checked.review)

    assert dump(path) == before
    assert raised.value.review != checked.review
    assert raised.value.review.cautions == (set() if caution is None else {caution})
    # 計算し直した内容を確認すれば、保存できる
    assert store.save(checked.data, raised.value.review) == raised.value.review.plan


def test_simultaneous_saves_of_same_file_store_it_once(store: EnergyStore, path: Path) -> None:
    checked = check(store, file_of(*BASE))

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(store.save, checked.data, checked.review) for _ in range(4)]
        errors = [future.exception() for future in futures]

    assert [type(error) for error in errors if error is not None] == [ReviewChangedError] * 3
    with open_database(path) as conn:
        assert len(list_imports(conn, ACTUAL)) == 1

    assert to_rows(store.read_all(ACTUAL)) == BASE


def test_simultaneous_saves_of_different_files_keep_both(store: EnergyStore) -> None:
    files = [check(store, file_of((f"2030/01/01 {hour:02}:00", 1, 1, 1, 1))) for hour in range(8)]

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda checked: store.save(checked.data, checked.review), files))

    # 画面で使う集計元も、最後の取り込みまで含む
    source = store.sources[ACTUAL]
    assert source.data.total(Item.GENERATION, source.period).total_wh == 8


def test_older_reload_does_not_replace_newer_one(store: EnergyStore, monkeypatch: pytest.MonkeyPatch) -> None:
    files = [check(store, file_of((f"2030/01/01 {hour:02}:00", 1, 1, 1, 1))) for hour in range(2)]
    first_reading = threading.Event()

    def load_slowly(conn: sqlite3.Connection, kind: SourceKind) -> EnergyData | None:
        data = load_data(conn, kind)
        if not first_reading.is_set():
            # 先に読み終えた古い結果が、後から届くようにする
            first_reading.set()
            time.sleep(0.3)

        return data

    monkeypatch.setattr("solar_energy_studio.store.load_data", load_slowly)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(store.save, files[0].data, files[0].review)
        assert first_reading.wait(timeout=10)
        second = executor.submit(store.save, files[1].data, files[1].review)
        first.result()
        second.result()

    source = store.sources[ACTUAL]
    assert source.data.total(Item.GENERATION, source.period).total_wh == 2


def broken_file(content: bytes) -> bytes:
    return content + "架空データ".encode()


@pytest.mark.parametrize(
    ("make_content", "error"),
    [
        (lambda: broken_file(file_of(OVERWRITE)), CsvError),
        # 30 分値を、1 時間値の計測元に入れる
        (lambda: write_readings(ACTUAL, 30, [reading(OVERWRITE)]), InvalidDataError),
    ],
)
def test_rejected_file_changes_nothing(
    store: EnergyStore, path: Path, make_content: Callable[[], bytes], error: type[Exception]
) -> None:
    save(store, file_of(*BASE))
    before, source = dump(path), store.sources[ACTUAL]

    with pytest.raises(error):
        check(store, make_content())

    assert dump(path) == before
    assert store.sources[ACTUAL] == source


def test_failure_while_saving_changes_nothing(store: EnergyStore, path: Path) -> None:
    save(store, file_of(*BASE))
    checked = check(store, file_of(OVERWRITE, ADD))
    with open_database(path) as conn:
        # 行を加えた後の、履歴の保存で失敗させる
        conn.execute("CREATE TRIGGER stop BEFORE INSERT ON reading_changes BEGIN SELECT RAISE(ABORT, 'secret'); END")

    before, source = dump(path), store.sources[ACTUAL]

    with pytest.raises(StorageError, match="DB を読み書きできませんでした") as raised:
        store.save(checked.data, checked.review)

    assert "secret" not in str(raised.value)
    assert dump(path) == before
    assert store.sources[ACTUAL] == source


def test_failure_after_saving_says_that_data_was_saved(store: EnergyStore, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise sqlite3.OperationalError

    checked = check(store, file_of(*BASE))
    monkeypatch.setattr("solar_energy_studio.store.load_data", fail)

    with pytest.raises(ReloadError):
        store.save(checked.data, checked.review)

    assert to_rows(store.read_all(ACTUAL)) == BASE

    # 選び直すと DB は変わらないが、反映できていなかったデータを読み込む
    monkeypatch.undo()
    assert counts(save(store, file_of(*BASE))) == (0, 0, 0, 0)
    source = store.sources[ACTUAL]
    assert source.data.total(Item.CONSUMPTION, source.period).total_wh == 1100


@pytest.mark.parametrize(("row", "is_same"), [(BASE[0], True), (KEEP, True), (OVERWRITE, False), (FILL, False)])
def test_loaded_data_is_replaced_only_when_values_change(
    store: EnergyStore, path: Path, row: Row, is_same: bool
) -> None:
    save(store, file_of(*BASE))
    before = store.sources[ACTUAL]

    save(store, file_of(row))

    assert (store.sources[ACTUAL] == before) is is_same
    with open_database(path) as conn:
        assert len(list_imports(conn, ACTUAL)) == 2


def test_file_with_only_blanks_is_saved_but_not_shown(store: EnergyStore) -> None:
    assert counts(save(store, file_of(("2030/01/01 10:00", None, None, None, None)))) == (1, 0, 0, 0)

    assert not store.sources
