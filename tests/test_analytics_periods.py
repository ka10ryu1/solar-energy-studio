"""集計単位の区切りと、比較する期間のテスト。期待値は暦から手で決めた。"""

from datetime import UTC, datetime, timedelta

import pytest
from analytics_helpers import day, days, hours
from storage_helpers import jst

from solar_energy_studio.analytics.periods import (
    ComparisonBase,
    Period,
    Span,
    Unit,
    available_comparisons,
    comparison_periods,
    recent_period,
    split_by_unit,
)

DAY, WEEK, MONTH, YEAR = ComparisonBase


def test_period_is_converted_to_japan_time() -> None:
    period = Period(datetime(2029, 12, 31, 15, tzinfo=UTC), datetime(2030, 1, 1, 15, tzinfo=UTC))

    assert period.start.isoformat() == "2030-01-01T00:00:00+09:00"
    assert period.end.isoformat() == "2030-01-02T00:00:00+09:00"


def test_invalid_period_is_rejected() -> None:
    start = jst("2030/01/01 00:00")

    with pytest.raises(ValueError, match="タイムゾーン"):
        Period(datetime(2030, 1, 1), start + timedelta(days=1))

    with pytest.raises(ValueError, match="タイムゾーン"):
        Period(start, datetime(2030, 1, 2))

    with pytest.raises(ValueError, match="後にしてください"):
        Period(start, start)


@pytest.mark.parametrize(
    ("unit", "period", "expected"),
    [
        (
            Unit.HOUR,
            hours("2030/01/01 23:00", "2030/01/02 01:00"),
            [hours("2030/01/01 23:00", "2030/01/02 00:00"), hours("2030/01/02 00:00", "2030/01/02 01:00")],
        ),
        (
            Unit.DAY,
            hours("2030/01/01 23:00", "2030/01/02 01:00"),
            [day("2030/01/01"), day("2030/01/02")],
        ),
        # 終わりは期間に含まれないので、次の日は返さない
        (Unit.DAY, day("2030/01/01"), [day("2030/01/01")]),
        # 2030/1/6 は日曜、1/7 は月曜。年をまたぐ週もある
        (
            Unit.WEEK,
            days("2030/01/06", "2030/01/07"),
            [days("2029/12/31", "2030/01/06"), days("2030/01/07", "2030/01/13")],
        ),
        # 2028 年はうるう年
        (
            Unit.MONTH,
            days("2028/01/31", "2028/03/01"),
            [days("2028/01/01", "2028/01/31"), days("2028/02/01", "2028/02/29"), days("2028/03/01", "2028/03/31")],
        ),
        (Unit.MONTH, day("2030/02/28"), [days("2030/02/01", "2030/02/28")]),
        (
            Unit.YEAR,
            days("2028/12/31", "2029/01/01"),
            [days("2028/01/01", "2028/12/31"), days("2029/01/01", "2029/12/31")],
        ),
    ],
)
def test_period_is_split_at_calendar_boundaries(unit: Unit, period: Period, expected: list[Period]) -> None:
    assert list(split_by_unit(period, unit)) == expected


@pytest.mark.parametrize(
    ("selected", "base", "expected"),
    [
        (day("2030/01/01"), DAY, day("2029/12/31")),
        (days("2030/01/07", "2030/01/13"), WEEK, days("2029/12/31", "2030/01/06")),
        # 終わった月・年どうしは、日数が違っても全体を比べる
        (days("2030/02/01", "2030/02/28"), MONTH, days("2030/01/01", "2030/01/31")),
        (days("2030/03/01", "2030/03/31"), MONTH, days("2030/02/01", "2030/02/28")),
        (days("2030/01/01", "2030/01/31"), MONTH, days("2029/12/01", "2029/12/31")),
        (days("2029/02/01", "2029/02/28"), YEAR, days("2028/02/01", "2028/02/29")),
        (days("2028/01/01", "2028/12/31"), YEAR, days("2027/01/01", "2027/12/31")),
        # 月の途中から月末までは、同じ日付どうしで比べる
        (days("2030/02/15", "2030/02/28"), MONTH, days("2030/01/15", "2030/01/28")),
        (day("2029/02/28"), YEAR, day("2028/02/28")),
        # 前月に同じ日がなければ、前月の月末までと比べる
        (days("2030/03/01", "2030/03/28"), MONTH, days("2030/02/01", "2030/02/28")),
        (days("2030/03/01", "2030/03/30"), MONTH, days("2030/02/01", "2030/02/28")),
        (days("2028/03/01", "2028/03/29"), MONTH, days("2028/02/01", "2028/02/29")),
        (day("2030/03/31"), MONTH, day("2030/02/28")),
        # 2/29 の前年同日は 2/28
        (day("2028/02/29"), YEAR, day("2027/02/28")),
        (days("2028/02/10", "2028/02/29"), YEAR, days("2027/02/10", "2027/02/28")),
        # 1 日の中の期間は、同じ時刻どうしで比べる
        (
            hours("2030/03/31 10:00", "2030/03/31 12:00"),
            MONTH,
            hours("2030/02/28 10:00", "2030/02/28 12:00"),
        ),
    ],
)
def test_comparison_base_of_whole_period(selected: Period, base: ComparisonBase, expected: Period) -> None:
    assert comparison_periods(selected, base) == (selected, expected)


@pytest.mark.parametrize(
    ("selected", "base", "data_end", "current", "expected"),
    [
        # 7/10 までのデータは、6/1〜10 と比べる
        (
            days("2030/07/01", "2030/07/31"),
            MONTH,
            "2030/07/11 00:00",
            days("2030/07/01", "2030/07/10"),
            days("2030/06/01", "2030/06/10"),
        ),
        # 最後の日も途中なら、同じ時刻までとする
        (
            days("2030/07/01", "2030/07/31"),
            MONTH,
            "2030/07/10 14:00",
            hours("2030/07/01 00:00", "2030/07/10 14:00"),
            hours("2030/06/01 00:00", "2030/06/10 14:00"),
        ),
        (
            day("2030/07/10"),
            DAY,
            "2030/07/10 14:00",
            hours("2030/07/10 00:00", "2030/07/10 14:00"),
            hours("2030/07/09 00:00", "2030/07/09 14:00"),
        ),
        (
            days("2030/01/07", "2030/01/13"),
            WEEK,
            "2030/01/09 00:00",
            days("2030/01/07", "2030/01/08"),
            days("2029/12/31", "2030/01/01"),
        ),
        # 前月に同じ日がなければ、前月の月末までと比べる
        (
            days("2030/03/01", "2030/03/31"),
            MONTH,
            "2030/03/30 14:00",
            hours("2030/03/01 00:00", "2030/03/30 14:00"),
            days("2030/02/01", "2030/02/28"),
        ),
        # 途中の年は月の境目で終わっていても、同じ日付までとする（2028/2/29 を含めない）
        (
            days("2029/01/01", "2029/12/31"),
            YEAR,
            "2029/03/01 00:00",
            days("2029/01/01", "2029/02/28"),
            days("2028/01/01", "2028/02/28"),
        ),
        # 前月・前年に同じ日がない 1 日の途中は、比較元の日の同じ時刻までとする
        (
            day("2028/02/29"),
            YEAR,
            "2028/02/29 14:00",
            hours("2028/02/29 00:00", "2028/02/29 14:00"),
            hours("2027/02/28 00:00", "2027/02/28 14:00"),
        ),
        # データが選択期間の後まであるか、選択期間の前で終わっていれば、縮めない
        (day("2030/07/10"), DAY, "2030/07/11 00:00", day("2030/07/10"), day("2030/07/09")),
        # 月末までのデータが揃っていれば、終わった月として前月の全体と比べる
        (
            days("2030/06/01", "2030/06/30"),
            MONTH,
            "2030/07/01 00:00",
            days("2030/06/01", "2030/06/30"),
            days("2030/05/01", "2030/05/31"),
        ),
        (day("2030/07/10"), DAY, "2030/08/01 00:00", day("2030/07/10"), day("2030/07/09")),
        (day("2030/07/10"), DAY, "2030/07/10 00:00", day("2030/07/10"), day("2030/07/09")),
    ],
)
def test_period_in_progress_is_compared_up_to_same_elapsed_time(
    selected: Period, base: ComparisonBase, data_end: str, current: Period, expected: Period
) -> None:
    assert comparison_periods(selected, base, jst(data_end)) == (current, expected)


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        (day("2030/01/01"), (DAY, WEEK, MONTH, YEAR)),
        (days("2030/01/01", "2030/01/02"), (WEEK, MONTH, YEAR)),
        (days("2030/01/07", "2030/01/13"), (WEEK, MONTH, YEAR)),
        (days("2030/03/01", "2030/03/31"), (MONTH, YEAR)),
        (days("2030/01/01", "2030/03/31"), (YEAR,)),
        (days("2028/01/01", "2028/12/31"), (YEAR,)),
        (days("2028/01/01", "2029/01/01"), ()),
    ],
)
def test_comparison_overlapping_selected_period_is_not_available(
    period: Period, expected: tuple[ComparisonBase, ...]
) -> None:
    assert available_comparisons(period) == expected


@pytest.mark.parametrize(
    ("data_end", "span", "expected"),
    [
        ("2030/06/16 00:00", Span.WEEK, days("2030/06/09", "2030/06/15")),
        ("2030/06/16 00:00", Span.MONTH, days("2030/05/16", "2030/06/15")),
        ("2030/06/16 00:00", Span.YEAR, days("2029/06/16", "2030/06/15")),
        # 日の途中で終わるデータでは、その日を最後まで含める
        ("2030/06/15 14:00", Span.WEEK, days("2030/06/09", "2030/06/15")),
        # 月末と、前の月に同じ日がない場合
        ("2030/04/01 00:00", Span.MONTH, days("2030/03/01", "2030/03/31")),
        ("2030/03/31 00:00", Span.MONTH, days("2030/03/01", "2030/03/30")),
        ("2030/03/01 00:00", Span.MONTH, days("2030/01/29", "2030/02/28")),
        # うるう日
        ("2028/03/01 00:00", Span.YEAR, days("2027/03/01", "2028/02/29")),
    ],
)
def test_recent_period_ends_on_last_day_with_data(data_end: str, span: Span, expected: Period) -> None:
    assert recent_period(jst(data_end), span) == expected


def test_recent_period_can_be_compared_on_any_day() -> None:
    # うるう年を含む 2 年間の、どの日で終わっても、前月・前年同期の期間と重ならない
    for offset in range(731):
        end = jst("2027/06/01 00:00") + timedelta(days=offset)

        assert {MONTH, YEAR} <= set(available_comparisons(recent_period(end, Span.MONTH)))
        assert YEAR in available_comparisons(recent_period(end, Span.YEAR))
