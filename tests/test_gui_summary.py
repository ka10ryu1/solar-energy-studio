"""サマリーの文字のテスト。期待値は、毎時の値と日数から手で計算した。"""

import pytest
from analytics_helpers import data, days, hours
from gui_helpers import steady, view_of

from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.summary import Comparison, Figure, build_summary
from solar_energy_studio.gui.text import format_kwh, format_length, format_period
from solar_energy_studio.models import MeanWh, Wh

FEBRUARY, MARCH = days("2030/02/01", "2030/02/28"), days("2030/03/01", "2030/03/31")
PREVIOUS_MONTH, PREVIOUS_YEAR = ComparisonBase.PREVIOUS_MONTH, ComparisonBase.PREVIOUS_YEAR


def test_totals_of_selected_period() -> None:
    summary = build_summary(view_of(data(steady(FEBRUARY), steady(MARCH))))

    # 31 日 × 24 時間 = 744 時間
    assert summary.period == "2030/3/1〜3/31（31日間）"
    assert summary.generation == Figure("発電量", "223.20 kWh", None)
    assert summary.others == (
        Figure("消費量", "372.00 kWh", None),
        Figure("売電量", "74.40 kWh", None),
        Figure("買電量", "297.60 kWh", None),
    )


def test_different_length_is_shown_with_daily_means() -> None:
    comparison = build_summary(view_of(data(steady(FEBRUARY), steady(MARCH)), base=PREVIOUS_MONTH)).comparison

    # 毎時 300 Wh で変わらなくても、日数の違いだけで 201.60 kWh から 10.7% 増える
    assert comparison == Comparison(
        "前月比 ▲ +10.7%（+21.60 kWh）",
        None,
        "前月 2030/2/1〜2/28：201.60 kWh",
        (
            "日数が違います：選択期間 31日間、比較元 28日間",
            "1日あたりの平均：選択期間 7.20 kWh、比較元 7.20 kWh",
        ),
    )


def test_same_length_has_no_notes() -> None:
    values = data(steady(days("2030/03/18", "2030/03/24"), 600), steady(days("2030/03/25", "2030/03/31")))

    comparison = build_summary(view_of(values, Span.WEEK, ComparisonBase.PREVIOUS_WEEK)).comparison

    # 7 日 × 24 時間で、100.80 kWh から 50.40 kWh に減る
    assert comparison == Comparison("前週比 ▼ -50.0%（-50.40 kWh）", None, "前週 2030/3/18〜3/24：100.80 kWh", ())


def test_no_change_is_shown_without_direction() -> None:
    values = data(steady(days("2030/03/18", "2030/03/31")))

    comparison = build_summary(view_of(values, Span.WEEK, ComparisonBase.PREVIOUS_WEEK)).comparison

    assert comparison.change == "前週比 ±0.0%（±0 kWh）"


def test_rate_is_not_computable_when_base_is_zero() -> None:
    comparison = build_summary(view_of(data(steady(FEBRUARY, 0), steady(MARCH)), base=PREVIOUS_MONTH)).comparison

    assert comparison.change == "前月比 算出不能（+223.20 kWh）"
    assert comparison.reason == "前月の発電量が 0 のため、増減率を計算できません"
    assert comparison.base == "前月 2030/2/1〜2/28：0 kWh"


def test_comparison_without_base_data_shows_reason() -> None:
    comparison = build_summary(view_of(data(steady(FEBRUARY), steady(MARCH)), base=PREVIOUS_YEAR)).comparison

    assert comparison == Comparison(
        "前年同期比 算出不能",
        "比較には 90% 以上のデータが必要です（前年同期は 0.0%）",
        "前年同期 2029/3/1〜3/31：データなし",
        ("前年同期のデータは 0/744時間（0.0%）",),
    )


def test_reason_names_every_period_short_of_data() -> None:
    values = data(steady(days("2030/02/01", "2030/02/14")), steady(days("2030/03/18", "2030/03/31")))

    comparison = build_summary(view_of(values, base=PREVIOUS_MONTH)).comparison

    # 14/31 日と 14/28 日
    assert comparison.change == "前月比 算出不能"
    assert comparison.reason == "比較には 90% 以上のデータが必要です（選択期間は 45.1%、前月は 50.0%）"


def test_partly_missing_total_shows_how_much_is_available() -> None:
    values = data(steady(days("2030/02/01", "2030/03/30")), steady(hours("2030/03/31 01:00", "2030/04/01 00:00")))

    summary = build_summary(view_of(values))

    # 743/744 = 99.87% を四捨五入して 100% と見せない
    assert summary.generation == Figure("発電量", "222.90 kWh", "データは 743/744時間（99.8%）")


def test_total_without_any_value_is_not_shown_as_zero() -> None:
    summary = build_summary(view_of(data(steady(MARCH, generation=None, consumption=0))))

    assert summary.generation == Figure("発電量", "欠損", "データは 0/744時間（0.0%）")
    assert summary.others[0] == Figure("消費量", "0 kWh", None)


def test_period_in_progress_is_compared_up_to_last_data() -> None:
    values = data(steady(hours("2030/02/01 00:00", "2030/03/15 14:00")))

    summary = build_summary(view_of(values, Span.WEEK, ComparisonBase.PREVIOUS_WEEK))

    # 3/9 0:00 から 3/15 14:00 までの 158 時間
    assert summary.period == "2030/3/9〜3/15（7日間）"
    assert summary.generation == Figure("発電量", "47.40 kWh", "データは 158/168時間（94.0%）")
    assert summary.comparison == Comparison(
        "前週比 ±0.0%（±0 kWh）",
        None,
        "前週 2030/3/2〜2030/3/8 14:00：47.40 kWh",
        ("データがある 2030/3/9〜2030/3/15 14:00 の分で比べています",),
    )


def test_half_hour_intervals_are_shown_in_hours() -> None:
    readings = steady(hours("2030/03/31 00:00", "2030/04/01 00:00"))
    values = EnergyData(readings[:-1], 30)

    # 24 区間（12 時間）のうち、最後の 1 時間の行だけがない。1 時間ごとの行は、30 分値では半分しか揃わない
    assert build_summary(view_of(values, Span.WEEK)).generation.note == "データは 11.5/168時間（6.8%）"


@pytest.mark.parametrize(
    ("energy_wh", "expected"),
    [(Wh(0), "0"), (MeanWh(0.0), "0"), (MeanWh(4.0), "0.00"), (Wh(10), "0.01"), (Wh(1_234_560), "1,234.56")],
)
def test_zero_is_distinguished_from_rounded_value(energy_wh: Wh | MeanWh, expected: str) -> None:
    assert format_kwh(energy_wh) == expected


@pytest.mark.parametrize(
    ("period", "text", "length"),
    [
        (days("2030/03/01", "2030/03/01"), "2030/3/1", "1日間"),
        (days("2029/12/31", "2030/01/06"), "2029/12/31〜2030/1/6", "7日間"),
        (hours("2030/03/01 00:00", "2030/03/01 14:00"), "2030/3/1〜2030/3/1 14:00", "14時間"),
        (hours("2030/03/01 00:00", "2030/03/02 14:30"), "2030/3/1〜2030/3/2 14:30", "1日と14.5時間"),
    ],
)
def test_period_is_shown_with_last_day_included(period: Period, text: str, length: str) -> None:
    assert (format_period(period), format_length(period)) == (text, length)
