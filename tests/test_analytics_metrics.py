"""期間の統計・移動平均・比較のテスト。値はすべて架空で、期待値は手計算で決めた。"""

import pytest
from analytics_helpers import constant, data, day, days, hours

from solar_energy_studio.analytics.metrics import available_windows, compare, moving_average, summarize
from solar_energy_studio.analytics.periods import ComparisonBase, Period, Unit
from solar_energy_studio.analytics.totals import EnergyData, aggregate
from solar_energy_studio.models import EstimatedItem, Item

GENERATION = Item.GENERATION
DAY, WEEK, MONTH, YEAR = ComparisonBase


def means(source: EnergyData, unit: Unit, period: Period, window_days: int) -> list[float | None]:
    return [average.mean_wh for average in moving_average(source, GENERATION, unit, period, window_days)]


def test_summary_of_complete_days() -> None:
    # 1 日の合計は 240、480、2400、240 Wh
    source = data(
        constant(day("2030/01/01"), 10),
        constant(day("2030/01/02"), 20),
        constant(day("2030/01/03"), 100),
        constant(day("2030/01/04"), 10),
    )

    summary = summarize(source, GENERATION, Unit.DAY, days("2030/01/01", "2030/01/04"))

    assert summary.total.total_wh == 3360
    assert summary.total.coverage == 1
    assert summary.maximum is not None
    assert (summary.maximum.period, summary.maximum.total_wh) == (day("2030/01/03"), 2400)
    # 同じ値なら早いほう
    assert summary.minimum is not None
    assert (summary.minimum.period, summary.minimum.total_wh) == (day("2030/01/01"), 240)
    assert (summary.mean_wh, summary.mean_units) == (840.0, 4)


def test_summary_depends_on_unit() -> None:
    # 1 月は 31 日 x 240 = 7440、2 月は 28 日 x 480 = 13440
    source = data(constant(days("2030/01/01", "2030/01/31"), 10), constant(days("2030/02/01", "2030/02/28"), 20))
    period = days("2030/01/01", "2030/02/28")

    by_month = summarize(source, GENERATION, Unit.MONTH, period)
    by_hour = summarize(source, GENERATION, Unit.HOUR, period)

    assert by_month.minimum is not None
    assert by_month.minimum.total_wh == 7440
    assert (by_month.mean_wh, by_month.mean_units) == (10440.0, 2)
    assert by_hour.maximum is not None
    assert by_hour.maximum.total_wh == 20
    # 20880 / 1416 時間
    assert by_hour.mean_wh == pytest.approx(14.745762711864407)
    assert by_month.total == by_hour.total


def test_partial_unit_is_excluded_from_minimum_and_mean() -> None:
    # 1/3 は 23 時間分で、充足率は 90% を超えるが途中まで
    source = data(
        constant(days("2030/01/01", "2030/01/02"), 10), constant(hours("2030/01/03 00:00", "2030/01/03 23:00"), 1)
    )

    summary = summarize(source, GENERATION, Unit.DAY, days("2030/01/01", "2030/01/04"))

    assert summary.minimum is not None
    assert summary.minimum.period == day("2030/01/01")
    assert (summary.mean_wh, summary.mean_units) == (240.0, 2)
    assert summary.total.total_wh == 503
    assert summary.total.is_partial


def test_partial_unit_can_be_maximum() -> None:
    # 途中の時点でほかの日を超えていれば、1 日の終わりにも最大のままになる
    source = data(constant(day("2030/01/01"), 10), constant(hours("2030/01/02 00:00", "2030/01/02 12:00"), 100))

    summary = summarize(source, GENERATION, Unit.DAY, days("2030/01/01", "2030/01/02"))

    assert summary.maximum is not None
    assert (summary.maximum.total_wh, summary.maximum.is_partial) == (1200, True)
    assert summary.minimum is not None
    assert summary.minimum.total_wh == 240


@pytest.mark.parametrize(
    ("missing_hours", "expected_minimum", "expected_units"),
    # 1 日の充足率は、2 時間の欠損で 91.7%、3 時間の欠損で 87.5%
    [(2, 22, 3), (3, 240, 2)],
)
def test_unit_with_many_missing_values_is_excluded_from_minimum(
    missing_hours: int, expected_minimum: int, expected_units: int
) -> None:
    source = data(
        constant(day("2030/01/01"), 10),
        constant(hours("2030/01/02 00:00", f"2030/01/02 {24 - missing_hours}:00"), 1),
        constant(day("2030/01/03"), 10),
    )

    summary = summarize(source, GENERATION, Unit.DAY, days("2030/01/01", "2030/01/03"))

    assert summary.minimum is not None
    assert summary.minimum.total_wh == expected_minimum
    assert summary.mean_units == expected_units


def test_summary_without_comparable_units() -> None:
    empty = summarize(data(), GENERATION, Unit.DAY, day("2030/01/01"))
    assert (empty.total.total_wh, empty.maximum, empty.minimum, empty.mean_wh, empty.mean_units) == (
        None,
        None,
        None,
        None,
        0,
    )

    source = data(constant(hours("2030/01/01 10:00", "2030/01/01 11:00"), 5))
    single = summarize(source, GENERATION, Unit.DAY, day("2030/01/01"))
    assert single.maximum is not None
    assert single.maximum.total_wh == 5
    assert (single.minimum, single.mean_wh, single.mean_units) == (None, None, 0)


def test_windows_shorter_than_unit_are_not_available() -> None:
    assert {unit: available_windows(unit) for unit in Unit} == {
        Unit.HOUR: (7, 30, 90),
        Unit.DAY: (7, 30, 90),
        Unit.WEEK: (7, 30, 90),
        # 31 日の月より短い 30 日も使えない
        Unit.MONTH: (90,),
        Unit.YEAR: (),
    }

    for unit, window_days in [(Unit.MONTH, 30), (Unit.YEAR, 90), (Unit.DAY, 1)]:
        with pytest.raises(ValueError, match="使えない移動平均"):
            moving_average(data(), GENERATION, unit, day("2030/01/01"), window_days)


def test_moving_average_uses_days_before_selected_period() -> None:
    # 1/1〜7 は 1 日 240 Wh、1/8 は 1 日 1920 Wh
    source = data(constant(days("2030/01/01", "2030/01/07"), 10), constant(day("2030/01/08"), 80))

    # 1/8 までの 7 日間は 240 x 6 + 1920 = 3360 Wh で、1 日あたり 480 Wh
    assert means(source, Unit.DAY, days("2030/01/07", "2030/01/08"), 7) == [240, 480]
    # 1/8 の最後の 1 時間までの 7 日間も同じで、1 時間あたり 20 Wh
    assert means(source, Unit.HOUR, hours("2030/01/08 23:00", "2030/01/09 00:00"), 7) == [20]


@pytest.mark.parametrize("window_days", [7, 30, 90])
def test_moving_average_is_scaled_to_unit_length(window_days: int) -> None:
    source = data(constant(days("2030/01/01", "2030/12/31"), 10))

    assert means(source, Unit.HOUR, hours("2030/06/30 23:00", "2030/07/01 00:00"), window_days) == [10]
    assert means(source, Unit.DAY, day("2030/06/30"), window_days) == [240]
    assert means(source, Unit.WEEK, day("2030/06/30"), window_days) == [1680]


def test_moving_average_by_month_is_scaled_to_days_of_month() -> None:
    source = data(constant(days("2030/01/01", "2030/12/31"), 10))

    # 6 月は 30 日、7 月は 31 日
    assert means(source, Unit.MONTH, days("2030/06/01", "2030/07/31"), 90) == [7200, 7440]


def test_moving_average_requires_sufficient_window() -> None:
    # 7 日の窓は 168 時間。90% は 151.2 時間なので、152 時間から求められる
    source = data(constant(days("2030/01/01", "2030/01/10"), 10))
    period = hours("2030/01/07 06:00", "2030/01/07 09:00")

    averages = moving_average(source, GENERATION, Unit.HOUR, period, 7)

    assert [average.mean_wh for average in averages] == [None, 10.0, 10.0]
    assert [average.coverage for average in averages] == [151 / 168, 152 / 168, 153 / 168]


def test_moving_average_ignores_missing_values() -> None:
    # 16 時間の欠損は、0 とみなさずに除いて平均する。30 日の窓は 720 時間
    source = data(
        constant(days("2030/01/01", "2030/01/29"), 10),
        constant(hours("2030/01/30 00:00", "2030/01/30 16:00"), None),
        constant(hours("2030/01/30 16:00", "2030/01/31 00:00"), 10),
    )

    (average,) = moving_average(source, GENERATION, Unit.DAY, day("2030/01/30"), 30)

    assert average.mean_wh == 240.0
    assert average.coverage == 704 / 720


def test_moving_average_of_unit_in_progress_ends_at_data_end() -> None:
    # 1/1〜7 は 10、1/8 0:00〜12:00 は 80。12:00 までの 7 日間は 156 x 10 + 12 x 80 = 2520 Wh で、1 日あたり 360 Wh
    source = data(
        constant(days("2030/01/01", "2030/01/07"), 10), constant(hours("2030/01/08 00:00", "2030/01/08 12:00"), 80)
    )

    averages = moving_average(source, GENERATION, Unit.DAY, days("2030/01/08", "2030/01/09"), 7)

    assert [(average.mean_wh, average.coverage) for average in averages] == [(360, 1), (None, 0)]
    # 週（1/7〜13）では 7 日分に換算する
    assert means(source, Unit.WEEK, day("2030/01/08"), 7) == [2520]


def test_moving_average_is_not_available_after_data_end() -> None:
    # 1/30 の終わりまでのデータがあると、1/31 までの 30 日の窓も充足率は 90% を超えるが、1/31 の値は出さない
    source = data(constant(days("2030/01/01", "2030/01/30"), 10))

    assert means(source, Unit.DAY, days("2030/01/30", "2030/02/01"), 30) == [240, None, None]


def test_moving_average_does_not_depend_on_selected_period() -> None:
    source = data(constant(days("2030/01/01", "2030/01/15"), 10), constant(days("2030/01/16", "2030/01/31"), 20))

    # 1/14〜20 の週は、1/16 までを選んでも週の全体を窓にする。2 日 x 240 + 5 日 x 480 = 2880
    assert means(source, Unit.WEEK, days("2030/01/14", "2030/01/16"), 7) == [2880]
    assert means(source, Unit.WEEK, days("2030/01/14", "2030/01/20"), 7) == [2880]


def test_moving_average_without_data() -> None:
    (average,) = moving_average(data(), GENERATION, Unit.DAY, day("2030/01/01"), 7)

    assert (average.mean_wh, average.coverage) == (None, 0)


def test_moving_average_of_estimate_is_marked_as_estimate() -> None:
    # 発電だけがあるので、そのまま充電とみなす
    source = data(constant(days("2030/01/01", "2030/01/07"), 100))

    (average,) = moving_average(source, EstimatedItem.CHARGE, Unit.DAY, day("2030/01/07"), 7)

    assert average.mean_wh == 2400.0
    assert average.item is EstimatedItem.CHARGE


def test_finished_months_are_compared_by_total() -> None:
    # 1 月は 31 日 x 240 = 7440、2 月は 28 日 x 360 = 10080
    source = data(constant(days("2030/01/01", "2030/01/31"), 10), constant(days("2030/02/01", "2030/03/31"), 15))

    result = compare(source, GENERATION, days("2030/02/01", "2030/02/28"), MONTH)

    assert (result.current.total_wh, result.base.total_wh) == (10080, 7440)
    assert result.delta_wh == 2640
    assert result.rate == pytest.approx(0.3548387096774194)
    assert (result.current_daily_mean_wh, result.base_daily_mean_wh) == (360.0, 240.0)


@pytest.mark.parametrize(
    ("period", "base", "base_period", "totals", "rate"),
    [
        # 2 月に 29〜31 日がないため、比較元は 4 日や 1 日だけになる
        (days("2030/03/25", "2030/03/31"), MONTH, days("2030/02/25", "2030/02/28"), (1680, 960), 0.75),
        (days("2030/03/29", "2030/03/31"), MONTH, day("2030/02/28"), (720, 240), 2),
        (days("2028/02/28", "2028/02/29"), YEAR, day("2027/02/28"), (480, 240), 1),
        # 月をまたぐと、比較元のほうが長くなることもある
        (days("2030/02/25", "2030/03/03"), MONTH, days("2030/01/25", "2030/02/03"), (1680, 2400), -0.3),
        # 終わった月どうし
        (days("2030/04/01", "2030/04/30"), MONTH, days("2030/03/01", "2030/03/31"), (7200, 7440), -240 / 7440),
    ],
)
def test_different_length_is_reported(
    period: Period, base: ComparisonBase, base_period: Period, totals: tuple[int, int], rate: float
) -> None:
    # 毎日 240 Wh で変わらないのに、期間の長さの違いだけで増減する
    source = data(constant(days("2027/01/01", "2030/12/31"), 10))

    result = compare(source, GENERATION, period, base)

    assert result.base.period == base_period
    assert (result.current.total_wh, result.base.total_wh) == totals
    assert result.rate == pytest.approx(rate)
    assert result.has_different_length
    assert (result.current_daily_mean_wh, result.base_daily_mean_wh) == (240.0, 240.0)


@pytest.mark.parametrize(
    ("period", "base"),
    [
        (days("2030/03/20", "2030/03/26"), MONTH),
        (days("2030/03/25", "2030/03/31"), WEEK),
        # 前月に同じ日がなくても、1 日どうしなら長さは同じ
        (day("2030/03/31"), MONTH),
        (day("2028/02/29"), YEAR),
    ],
)
def test_same_length_is_not_reported_as_different(period: Period, base: ComparisonBase) -> None:
    result = compare(data(constant(days("2027/01/01", "2030/12/31"), 10)), GENERATION, period, base)

    assert (result.delta_wh, result.has_different_length) == (0, False)


def test_only_daily_mean_of_comparison_compensates_for_missing_values() -> None:
    # 1/2 は 2 時間の欠損があり、合計は 22 時間 x 10 = 220 Wh
    source = data(constant(day("2030/01/01"), 10), constant(hours("2030/01/02 02:00", "2030/01/03 00:00"), 10))

    result = compare(source, GENERATION, day("2030/01/02"), DAY)
    summary = summarize(source, GENERATION, Unit.DAY, day("2030/01/02"))

    assert result.delta_wh == -20
    assert result.current_daily_mean_wh == 240.0
    assert (summary.mean_wh, summary.mean_units) == (220.0, 1)


def test_month_in_progress_is_compared_up_to_same_day() -> None:
    # 6 月は 1〜10 日が 240 Wh、11 日からが 2400 Wh。7 月は 1 日 120 Wh で、10 日までで 1200 Wh
    source = data(
        constant(days("2030/06/01", "2030/06/10"), 10),
        constant(days("2030/06/11", "2030/06/30"), 100),
        constant(hours("2030/07/01 00:00", "2030/07/11 00:00"), 5),
    )

    result = compare(source, GENERATION, days("2030/07/01", "2030/07/31"), MONTH)

    assert result.current.period == days("2030/07/01", "2030/07/10")
    assert result.base.period == days("2030/06/01", "2030/06/10")
    assert (result.current.total_wh, result.base.total_wh, result.delta_wh, result.rate) == (1200, 2400, -1200, -0.5)
    assert not result.has_different_length
    # 縮めたことは、選択期間の合計と比べると分かる
    assert source.total(GENERATION, days("2030/07/01", "2030/07/31")).is_partial


def test_daily_mean_uses_whole_days_only() -> None:
    # 7/1 は 240 Wh。7/2 は 12:00 までで、端数の 12 時間は平均に使わない
    source = data(constant(day("2030/07/01"), 10), constant(hours("2030/07/02 00:00", "2030/07/02 12:00"), 100))

    result = compare(source, GENERATION, days("2030/07/01", "2030/07/07"), WEEK)
    assert result.current.total_wh == 1440
    assert result.current_daily_mean_wh == 240.0

    # 1 日に満たない期間は、1 日あたりの平均を出さない
    assert compare(source, GENERATION, day("2030/07/02"), DAY).current_daily_mean_wh is None


def test_rate_is_not_available_when_base_is_zero() -> None:
    source = data(constant(day("2030/01/01"), 0), constant(day("2030/01/02"), 10))

    result = compare(source, GENERATION, day("2030/01/02"), DAY)

    assert (result.base.total_wh, result.delta_wh, result.rate) == (0, 240, None)


def test_rate_is_zero_when_value_did_not_change() -> None:
    result = compare(data(constant(days("2030/01/01", "2030/01/02"), 10)), GENERATION, day("2030/01/02"), DAY)

    assert (result.delta_wh, result.rate) == (0, 0)


@pytest.mark.parametrize("missing_day", ["2030/01/01", "2030/01/02"])
@pytest.mark.parametrize(
    ("missing_hours", "is_comparable"),
    # 1 日の充足率は、2 時間の欠損で 91.7%、3 時間の欠損で 87.5%
    [(2, True), (3, False), (24, False)],
)
def test_comparison_requires_sufficient_data_in_both_periods(
    missing_day: str, missing_hours: int, is_comparable: bool
) -> None:
    # 前後の日のデータがあるので、欠けた時間はデータの範囲の外ではなく欠損になる
    readings = constant(days("2029/12/31", "2030/01/03"), 10)
    start = day(missing_day).start
    kept = [r for r in readings if not 0 <= (r.start_at - start).total_seconds() < missing_hours * 3600]

    result = compare(data(kept), GENERATION, day("2030/01/02"), DAY)

    assert (result.delta_wh is not None, result.rate is not None) == (is_comparable, is_comparable)
    means_wh = (result.base_daily_mean_wh, result.current_daily_mean_wh)
    # 欠損は 0 とみなさないので、1 日あたりの平均は変わらない
    assert means_wh == (
        (240.0, 240.0) if is_comparable else (None, 240.0) if missing_day == "2030/01/01" else (240.0, None)
    )


def test_coverage_of_exactly_90_percent_is_sufficient() -> None:
    # 10 時間のうち 9 時間
    source = data(
        constant(hours("2030/01/01 00:00", "2030/01/01 09:00"), 1), constant(days("2030/01/02", "2030/01/03"), 1)
    )
    period = hours("2030/01/02 00:00", "2030/01/02 10:00")

    result = compare(source, GENERATION, period, DAY)

    assert (result.base.coverage, result.delta_wh) == (0.9, 1)


def test_period_before_first_data_is_not_comparable() -> None:
    source = data(constant(day("2030/01/02"), 10))

    result = compare(source, GENERATION, day("2030/01/02"), DAY)

    assert (result.base.total_wh, result.base.available_intervals) == (None, 0)
    assert (result.delta_wh, result.rate) == (None, None)


@pytest.mark.parametrize("source", [data(), data(constant(day("2029/12/31"), 1))])
def test_selected_period_without_data_is_not_comparable(source: EnergyData) -> None:
    result = compare(source, GENERATION, day("2030/01/01"), DAY)

    assert result.current.total_wh is None
    assert (result.delta_wh, result.rate) == (None, None)


def test_overlapping_comparison_is_rejected() -> None:
    with pytest.raises(ValueError, match="長すぎて"):
        compare(data(), GENERATION, days("2030/01/01", "2030/03/31"), MONTH)


def test_leap_day_is_compared_with_february_28() -> None:
    source = data(constant(day("2027/02/28"), 10), constant(day("2027/03/01"), 99), constant(day("2028/02/29"), 20))

    result = compare(source, GENERATION, day("2028/02/29"), YEAR)

    assert (result.base.period, result.base.total_wh, result.rate) == (day("2027/02/28"), 240, 1)


def test_moving_average_matches_aggregate_order() -> None:
    source = data(constant(days("2030/01/01", "2030/01/31"), 10))
    period = days("2030/01/05", "2030/01/20")

    averages = moving_average(source, GENERATION, Unit.WEEK, period, 7)

    assert [a.period for a in averages] == [t.period for t in aggregate(source, GENERATION, Unit.WEEK, period)]
