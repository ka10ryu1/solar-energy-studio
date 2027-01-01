"""集計が、どのデータと期間でも満たす性質のテスト。値はすべて架空。

欠損・行の欠落・集計途中を含むデータと、2 月末や年末をまたぐ期間を、Hypothesis で作る。
"""

from datetime import timedelta
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from analytics_helpers import constant, days
from hypothesis import given, settings
from hypothesis import strategies as st
from storage_helpers import jst

from solar_energy_studio.analytics.metrics import available_windows, moving_average, summarize
from solar_energy_studio.analytics.periods import (
    ComparisonBase,
    Period,
    Unit,
    available_comparisons,
    comparison_periods,
    split_by_unit,
)
from solar_energy_studio.analytics.totals import EnergyData, aggregate
from solar_energy_studio.models import EnergyItem, EstimatedItem, Item, Reading, SourceKind, Wh
from solar_energy_studio.storage.database import open_database
from solar_energy_studio.storage.imports import ImportData, save_import
from solar_energy_studio.storage.readings import read_readings

HOUR = timedelta(hours=1)

energies = st.none() | st.integers(min_value=0, max_value=5000).map(Wh)
items: st.SearchStrategy[EnergyItem] = st.sampled_from([*Item, *EstimatedItem])
units = st.sampled_from(Unit)
# うるう年の 2 月末、平年の 2 月末、年末の前後 5 日間の時刻。計測値と期間が重なるように、範囲を絞る
moments = st.builds(
    lambda origin, offset: jst(origin) + offset * HOUR,
    st.sampled_from(["2028/02/25 00:00", "2028/12/27 00:00", "2029/02/24 00:00"]),
    st.integers(min_value=0, max_value=24 * 10 - 1),
)


@st.composite
def readings(draw: st.DrawFn) -> list[Reading]:
    """連続した計測値のまとまりを、いくつか組み合わせる。まとまりの間は、行の欠落になる。"""
    values = st.lists(st.tuples(energies, energies, energies, energies), min_size=1, max_size=40)
    blocks = draw(st.lists(st.tuples(moments, values), max_size=4))
    rows = {start + i * HOUR: row for start, block in blocks for i, row in enumerate(block)}
    return [Reading(start, *row) for start, row in rows.items()]


@st.composite
def periods(draw: st.DrawFn, max_days: int = 400) -> Period:
    start = draw(moments)
    return Period(start, start + draw(st.integers(1, 10 * 24) | st.integers(1, max_days * 24)) * HOUR)


@given(period=periods(), unit=units)
def test_units_are_contiguous_and_cover_period(period: Period, unit: Unit) -> None:
    parts = list(split_by_unit(period, unit))

    assert parts[0].start <= period.start < parts[0].end
    assert parts[-1].start < period.end <= parts[-1].end
    assert all(before.end == after.start for before, after in pairwise(parts))


@given(rows=readings(), item=items, unit=units, period=periods())
def test_unit_totals_add_up_to_period_total(rows: list[Reading], item: EnergyItem, unit: Unit, period: Period) -> None:
    source = EnergyData(rows, 60)

    totals = aggregate(source, item, unit, period)
    whole = source.total(item, period)

    assert sum(total.total_wh or 0 for total in totals) == (whole.total_wh or 0)
    assert sum(total.valued_intervals for total in totals) == whole.valued_intervals
    assert sum(total.available_intervals for total in totals) == whole.available_intervals
    assert all(0 <= t.valued_intervals <= t.available_intervals <= t.all_intervals for t in totals)


@given(data=st.data(), rows=readings(), item=items, unit=units, period=periods())
def test_order_of_readings_does_not_matter(
    data: st.DataObject, rows: list[Reading], item: EnergyItem, unit: Unit, period: Period
) -> None:
    shuffled = data.draw(st.permutations(rows))

    assert summarize(EnergyData(shuffled, 60), item, unit, period) == summarize(
        EnergyData(rows, 60), item, unit, period
    )


@given(data=st.data(), rows=readings(), item=items, period=periods())
def test_removing_values_does_not_raise_coverage(
    data: st.DataObject, rows: list[Reading], item: EnergyItem, period: Period
) -> None:
    removed = data.draw(st.sets(st.sampled_from(rows))) if rows else set()
    kept = [row for row in rows if row not in removed]

    before, after = EnergyData(rows, 60).total(item, period), EnergyData(kept, 60).total(item, period)

    assert after.coverage <= before.coverage


@given(rows=readings(), item=items, unit=units, period=periods())
def test_mean_is_between_minimum_and_maximum(rows: list[Reading], item: EnergyItem, unit: Unit, period: Period) -> None:
    summary = summarize(EnergyData(rows, 60), item, unit, period)

    if summary.mean_wh is not None:
        assert summary.minimum is not None
        assert summary.maximum is not None
        assert (summary.minimum.total_wh or 0) <= summary.mean_wh <= (summary.maximum.total_wh or 0)


@given(rows=readings(), period=periods())
def test_estimates_balance_with_measured_items(rows: list[Reading], period: Period) -> None:
    # 0 とみなす小さな差が出ないよう、100 Wh 単位の値にする
    complete = [
        Reading(row.start_at, *(Wh(value * 100) for value in values if value is not None))
        for row in rows
        if None not in (values := (row.generation_wh, row.consumption_wh, row.sell_wh, row.buy_wh))
    ]
    source = EnergyData(complete, 60)
    generation, consumption, sell, buy, charge, discharge = (
        source.total(item, period).total_wh or 0 for item in (*Item, *EstimatedItem)
    )

    assert charge - discharge == generation + buy - consumption - sell


@given(
    data=st.data(),
    wh=st.integers(min_value=0, max_value=5000),
    unit=st.sampled_from([unit for unit in Unit if available_windows(unit)]),
    period=periods(max_days=40),
)
def test_moving_average_of_constant_is_same_constant(data: st.DataObject, wh: int, unit: Unit, period: Period) -> None:
    window_days = data.draw(st.sampled_from(available_windows(unit)))
    parts = list(split_by_unit(period, unit))
    # 最初の窓から最後の単位まで、値を途切れさせない
    source = EnergyData(constant(Period(parts[0].start - timedelta(days=window_days), parts[-1].end), wh), 60)

    averages = moving_average(source, Item.GENERATION, unit, period, window_days)

    assert [average.mean_wh for average in averages] == [(part.end - part.start) / HOUR * wh for part in parts]


@given(selected=periods(), base=st.sampled_from(ComparisonBase), data=st.data())
def test_comparison_base_grows_with_data(selected: Period, base: ComparisonBase, data: st.DataObject) -> None:
    length = (selected.end - selected.start) // HOUR
    earlier, later = sorted(data.draw(st.lists(st.integers(1, length), min_size=2, max_size=2)))

    current, first = comparison_periods(selected, base, selected.start + earlier * HOUR)
    _, second = comparison_periods(selected, base, selected.start + later * HOUR)

    assert current == Period(selected.start, selected.start + earlier * HOUR)
    assert first.start == second.start
    assert first.end <= second.end


@given(selected=periods(max_days=40), base=st.sampled_from(ComparisonBase), data=st.data())
def test_available_comparison_never_overlaps(selected: Period, base: ComparisonBase, data: st.DataObject) -> None:
    length = (selected.end - selected.start) // HOUR
    data_end = selected.start + data.draw(st.integers(1, length)) * HOUR

    if base in available_comparisons(selected):
        assert comparison_periods(selected, base, data_end)[1].end <= selected.start


# DB のファイルを作るため、回数を減らす
@settings(max_examples=20)
@given(rows=readings(), item=items, unit=units, period=periods())
def test_importing_same_data_again_does_not_change_result(
    rows: list[Reading], item: EnergyItem, unit: Unit, period: Period
) -> None:
    data = ImportData(SourceKind.DEMO, 60, "test", tuple(rows))
    whole = days("2028/01/01", "2029/12/31")
    with TemporaryDirectory() as directory, open_database(Path(directory) / "solar-energy.sqlite3") as conn:
        results = []
        for _ in range(2):
            save_import(conn, data)
            source = EnergyData(read_readings(conn, SourceKind.DEMO, whole.start, whole.end), 60)
            results.append(aggregate(source, item, unit, period))

    assert results[0] == results[1] == aggregate(EnergyData(rows, 60), item, unit, period)
