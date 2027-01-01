"""期間・集計単位ごとの合計のテスト。値はすべて架空で、期待値は手計算で決めた。"""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from analytics_helpers import constant, data, day, days, hours
from storage_helpers import Row, import_data, reading

from solar_energy_studio.analytics.periods import Period, Unit
from solar_energy_studio.analytics.totals import EnergyData, EnergyTotal, aggregate
from solar_energy_studio.models import EstimatedItem, Item, Reading, SourceKind, Wh
from solar_energy_studio.storage.database import open_database
from solar_energy_studio.storage.imports import save_import
from solar_energy_studio.storage.readings import read_readings

GENERATION = Item.GENERATION
CHARGE, DISCHARGE = EstimatedItem


def counts(total: EnergyTotal) -> tuple[int | None, int, int, int]:
    return total.total_wh, total.valued_intervals, total.available_intervals, total.all_intervals


def test_value_belongs_to_unit_containing_its_start() -> None:
    # 2029/12/31 は月曜。日・週・月・年の境目の前後に、桁の違う値を置く
    readings = [
        reading(("2029/12/30 23:00", 1, 0, 0, 0)),
        reading(("2029/12/31 00:00", 20, 0, 0, 0)),
        reading(("2029/12/31 23:00", 300, 0, 0, 0)),
        reading(("2030/01/01 00:00", 4000, 0, 0, 0)),
    ]
    period = days("2029/12/30", "2030/01/01")

    def totals(unit: Unit) -> list[tuple[Period, int | None]]:
        return [(t.period, t.total_wh) for t in aggregate(data(readings), GENERATION, unit, period)]

    assert [wh for _, wh in totals(Unit.HOUR) if wh is not None] == [1, 20, 300, 4000]
    assert totals(Unit.DAY) == [(day("2029/12/30"), 1), (day("2029/12/31"), 320), (day("2030/01/01"), 4000)]
    assert totals(Unit.WEEK) == [(days("2029/12/24", "2029/12/30"), 1), (days("2029/12/31", "2030/01/06"), 4320)]
    assert totals(Unit.MONTH) == [
        (days("2029/12/01", "2029/12/31"), 321),
        (days("2030/01/01", "2030/01/31"), 4000),
    ]
    assert totals(Unit.YEAR) == [
        (days("2029/01/01", "2029/12/31"), 321),
        (days("2030/01/01", "2030/12/31"), 4000),
    ]


def test_utc_readings_are_grouped_by_japan_date() -> None:
    # UTC の 14 時は日本時間の 23 時、15 時は翌日の 0 時
    readings = [
        Reading(datetime(2030, 1, 1, 14, tzinfo=UTC), Wh(1), None, None, None),
        Reading(datetime(2030, 1, 1, 15, tzinfo=UTC), Wh(20), None, None, None),
    ]

    totals = aggregate(data(readings), GENERATION, Unit.DAY, days("2030/01/01", "2030/01/02"))

    assert [total.total_wh for total in totals] == [1, 20]


@pytest.mark.parametrize(("interval_minutes", "expected"), [(60, 8784), (30, 17568)])
def test_leap_year_has_366_days(interval_minutes: int, expected: int) -> None:
    empty = data([], interval_minutes=interval_minutes)

    assert empty.total(GENERATION, days("2028/01/01", "2028/12/31")).all_intervals == expected


def test_missing_value_and_missing_row_are_distinguished_from_zero() -> None:
    readings = [
        reading(("2030/01/01 00:00", 100, 0, 0, 0)),
        reading(("2030/01/01 01:00", None, 0, 0, 0)),
        # 02:00 は行がない
        reading(("2030/01/01 03:00", 0, 0, 0, 0)),
    ]

    total = data(readings).total(GENERATION, hours("2030/01/01 00:00", "2030/01/01 04:00"))

    assert counts(total) == (100, 2, 4, 4)
    assert (total.coverage, total.missing_intervals, total.is_partial) == (0.5, 2, False)
    # 別の項目の欠損には左右されない
    assert data(readings).total(Item.BUY, total.period).valued_intervals == 3


def test_total_without_any_value_is_not_zero() -> None:
    readings = [reading(("2030/01/01 00:00", None, 0, 0, 0)), reading(("2030/01/01 01:00", 0, 0, 0, 0))]

    missing, zero = aggregate(data(readings), GENERATION, Unit.HOUR, hours("2030/01/01 00:00", "2030/01/01 02:00"))

    assert missing.total_wh is None
    assert zero.total_wh == 0


def test_partial_period_is_distinguished_from_missing_values() -> None:
    # 1/2 6:00 から 1/4 12:00 までのデータで、1/3 に 3 時間の欠損がある
    source = data(
        constant(hours("2030/01/02 06:00", "2030/01/03 10:00"), 1),
        constant(hours("2030/01/03 13:00", "2030/01/04 12:00"), 1),
    )

    totals = aggregate(source, GENERATION, Unit.DAY, days("2030/01/01", "2030/01/05"))

    assert [counts(total) for total in totals] == [
        (None, 0, 0, 24),
        (18, 18, 18, 24),
        (21, 21, 24, 24),
        (12, 12, 12, 24),
        (None, 0, 0, 24),
    ]
    assert [total.is_partial for total in totals] == [True, True, False, True, True]
    assert [total.missing_intervals for total in totals] == [0, 0, 3, 0, 0]
    assert [total.coverage for total in totals] == [0, 0.75, 0.875, 0.5, 0]


def test_unit_cut_by_selected_period_is_partial() -> None:
    source = data(constant(days("2030/01/01", "2030/01/31"), 1))

    # 1/9（水）から 1/15（火）まで。週は 1/7（月）と 1/14（月）に始まる
    first, second = aggregate(source, GENERATION, Unit.WEEK, days("2030/01/09", "2030/01/15"))

    assert first.period == days("2030/01/07", "2030/01/13")
    assert counts(first) == (120, 120, 120, 168)
    assert counts(second) == (48, 48, 48, 168)
    assert first.is_partial
    assert second.is_partial


def test_unit_outside_selected_period_has_no_value() -> None:
    source = data(constant(days("2030/01/01", "2030/01/03"), 1))

    assert counts(source.total(GENERATION, day("2030/01/01"), day("2030/01/03"))) == (None, 0, 0, 24)


def test_order_of_readings_does_not_matter() -> None:
    source = data([reading(("2030/01/02 00:00", 20, 0, 0, 0)), reading(("2030/01/01 00:00", 1, 0, 0, 0))])

    totals = aggregate(source, GENERATION, Unit.DAY, days("2030/01/01", "2030/01/02"))

    assert [total.total_wh for total in totals] == [1, 20]
    assert source.period == hours("2030/01/01 00:00", "2030/01/02 01:00")


def test_rows_without_any_value_do_not_extend_data_range() -> None:
    # 書き出した時点より先の時間が空欄の行になっていても、データがあるとはみなさない
    source = data(
        [reading(("2030/01/01 00:00", None, None, None, None))],
        [reading(("2030/01/01 01:00", None, 5, None, None))],
        [reading(("2030/01/01 02:00", 7, None, None, None))],
        [reading(("2030/01/01 03:00", None, None, None, None))],
    )

    assert source.period == hours("2030/01/01 01:00", "2030/01/01 03:00")
    assert counts(source.total(GENERATION, day("2030/01/01"))) == (7, 1, 2, 24)


@pytest.mark.parametrize("rows", [[], [("2030/01/01 00:00", None, None, None, None)]])
def test_no_data(rows: list[Row]) -> None:
    source = data([reading(row) for row in rows])

    assert source.period is None
    assert [counts(total) for total in aggregate(source, GENERATION, Unit.DAY, day("2030/01/01"))] == [(None, 0, 0, 24)]


def test_single_reading() -> None:
    source = data([reading(("2030/01/01 10:00", 30, 0, 0, 0))])

    assert source.period == hours("2030/01/01 10:00", "2030/01/01 11:00")
    assert counts(source.total(GENERATION, day("2030/01/01"))) == (30, 1, 1, 24)


def test_charge_and_discharge_are_estimated_per_interval() -> None:
    # docs/architecture.md の例。昼に 1500 Wh 充電し、夜に 700 Wh 放電した日
    source = data(
        [
            reading(("2030/01/01 10:00", 3000, 500, 1000, 0)),
            reading(("2030/01/01 20:00", 0, 800, 0, 100)),
            # 系統からの充電も含む
            reading(("2030/01/01 22:00", 0, 100, 0, 350)),
            # 差が 0 なら、充電も放電も 0
            reading(("2030/01/01 23:00", 0, 100, 0, 100)),
        ]
    )

    charge, discharge = source.total(CHARGE, day("2030/01/01")), source.total(DISCHARGE, day("2030/01/01"))

    assert (charge.total_wh, charge.valued_intervals) == (1750, 4)
    assert (discharge.total_wh, discharge.valued_intervals) == (700, 4)
    assert isinstance(charge.item, EstimatedItem)
    assert not isinstance(source.total(GENERATION, day("2030/01/01")).item, EstimatedItem)


@pytest.mark.parametrize(
    ("net", "charge", "discharge"),
    [(-21, 0, 21), (-20, 0, 0), (-1, 0, 0), (0, 0, 0), (1, 0, 0), (20, 0, 0), (21, 21, 0)],
)
def test_difference_within_rounding_error_is_zero(net: int, charge: int, discharge: int) -> None:
    # 夜間に買った分と消費の差が、正味の充放電になる
    source = data([reading(("2030/01/01 22:00", 0, 500, 0, 500 + net))])

    assert counts(source.total(CHARGE, day("2030/01/01"))) == (charge, 1, 1, 24)
    assert counts(source.total(DISCHARGE, day("2030/01/01"))) == (discharge, 1, 1, 24)


def test_small_differences_are_ignored_per_interval() -> None:
    """合計してから 0 とみなすかを決めると、小さな差も積み重なって充電に見える。"""
    source = data([reading((f"2030/01/01 {hour:02}:00", 0, 500, 0, 520)) for hour in range(6)])

    assert source.total(CHARGE, day("2030/01/01")).total_wh == 0


@pytest.mark.parametrize("missing", range(4))
def test_estimate_requires_all_four_items(missing: int) -> None:
    values: list[int | None] = [3000, 500, 1000, 0]
    values[missing] = None
    generation, consumption, sell, buy = values
    source = data([reading(("2030/01/01 10:00", generation, consumption, sell, buy))])

    assert counts(source.total(CHARGE, day("2030/01/01"))) == (None, 0, 1, 24)
    assert counts(source.total(DISCHARGE, day("2030/01/01"))) == (None, 0, 1, 24)


@pytest.mark.parametrize(
    ("times", "interval_minutes", "message"),
    [
        (["2030/01/01 10:00", "2030/01/01 10:00"], 60, "同じ時刻"),
        (["2030/01/01 10:30"], 60, "倍数"),
        (["2030/01/01 10:00"], 0, "割り切る"),
        (["2030/01/01 10:00"], 45, "割り切る"),
        # 1 時間より長い区間のデータは、時間ごとに集計できない
        (["2030/01/01 10:00"], 120, "割り切る"),
    ],
)
def test_invalid_readings_are_rejected(times: list[str], interval_minutes: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        data([reading((time, 1, 0, 0, 0)) for time in times], interval_minutes=interval_minutes)


@pytest.mark.parametrize(
    "period", [hours("2030/01/01 00:30", "2030/01/02 00:00"), hours("2030/01/01 00:00", "2030/01/01 23:30")]
)
def test_period_not_aligned_to_interval_is_rejected(period: Period) -> None:
    source = data(constant(day("2030/01/01"), 1))

    with pytest.raises(ValueError, match="倍数"):
        source.total(GENERATION, period)

    with pytest.raises(ValueError, match="倍数"):
        aggregate(source, GENERATION, Unit.DAY, period)


def test_half_hour_readings() -> None:
    source = data(
        [reading(("2030/01/01 10:00", 10, 0, 0, 0)), reading(("2030/01/01 10:30", 5, 0, 0, 0))], interval_minutes=30
    )

    totals = aggregate(source, GENERATION, Unit.HOUR, hours("2030/01/01 10:00", "2030/01/01 11:00"))

    assert [counts(total) for total in totals] == [(15, 2, 2, 2)]


def test_reimported_and_corrected_readings_are_not_counted_twice(tmp_path: Path) -> None:
    def stored_total(conn: sqlite3.Connection) -> int | None:
        whole = (datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC))
        source = EnergyData(read_readings(conn, SourceKind.ACTUAL, *whole), 60)
        return source.total(GENERATION, day("2030/01/01")).total_wh

    first = import_data(("2030/01/01 10:00", 3000, 0, 0, 0), ("2030/01/01 11:00", 3200, 0, 0, 0))
    with open_database(tmp_path / "solar-energy.sqlite3") as conn:
        save_import(conn, first)
        assert stored_total(conn) == 6200

        save_import(conn, first)
        assert stored_total(conn) == 6200

        save_import(conn, import_data(("2030/01/01 11:00", 3100, 0, 0, 0)))
        assert stored_total(conn) == 6100
