"""集計単位の区切りと、比較する期間のテスト。期待値は暦から手で決めた。"""

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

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
    period_of_days,
    recent_period,
    shift_period,
    split_by_unit,
    whole_days,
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
        ("2030/06/16 00:00", Span.DAY, day("2030/06/15")),
        ("2030/06/15 01:00", Span.DAY, day("2030/06/15")),
        ("2030/06/16 00:00", Span.WEEK, days("2030/06/09", "2030/06/15")),
        ("2030/06/16 00:00", Span.MONTH, days("2030/05/16", "2030/06/15")),
        ("2030/06/16 00:00", Span.THREE_MONTHS, days("2030/03/16", "2030/06/15")),
        ("2030/06/16 00:00", Span.SIX_MONTHS, days("2029/12/16", "2030/06/15")),
        ("2030/06/16 00:00", Span.YEAR, days("2029/06/16", "2030/06/15")),
        # 日の途中で終わるデータでは、その日を最後まで含める
        ("2030/06/15 14:00", Span.WEEK, days("2030/06/09", "2030/06/15")),
        # 月末と、前の月に同じ日がない場合
        ("2030/04/01 00:00", Span.MONTH, days("2030/03/01", "2030/03/31")),
        ("2030/03/31 00:00", Span.MONTH, days("2030/03/01", "2030/03/30")),
        ("2030/03/01 00:00", Span.MONTH, days("2030/01/29", "2030/02/28")),
        # 5/31 の 3 か月前は、同じ日がないため 2 月の末日になる
        ("2030/06/01 00:00", Span.THREE_MONTHS, days("2030/03/01", "2030/05/31")),
        ("2028/06/01 00:00", Span.THREE_MONTHS, days("2028/03/01", "2028/05/31")),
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


@pytest.mark.parametrize("span", [Span.ALL, Span.CUSTOM])
def test_recent_period_needs_fixed_length(span: Span) -> None:
    with pytest.raises(ValueError, match="長さの決まった期間"):
        recent_period(jst("2030/06/16 00:00"), span)


@pytest.mark.parametrize(
    ("last_day", "span", "expected"),
    [
        ("2030/01/01", Span.DAY, [day("2030/01/01"), day("2029/12/31"), day("2029/12/30")]),
        (
            "2030/01/03",
            Span.WEEK,
            [days("2029/12/28", "2030/01/03"), days("2029/12/21", "2029/12/27"), days("2029/12/14", "2029/12/20")],
        ),
        # 月末から始めれば、どれも月の全体になる
        (
            "2030/03/31",
            Span.MONTH,
            [days("2030/03/01", "2030/03/31"), days("2030/02/01", "2030/02/28"), days("2030/01/01", "2030/01/31")],
        ),
        # 2/30 はないため、2 月の末日で区切る。その前は、最後の日と同じ 1/30 に戻る
        (
            "2030/03/30",
            Span.MONTH,
            [days("2030/03/01", "2030/03/30"), days("2030/01/31", "2030/02/28"), days("2029/12/31", "2030/01/30")],
        ),
        (
            "2028/02/29",
            Span.YEAR,
            [days("2027/03/01", "2028/02/29"), days("2026/03/01", "2027/02/28"), days("2025/03/01", "2026/02/28")],
        ),
        (
            "2030/01/15",
            Span.SIX_MONTHS,
            [days("2029/07/16", "2030/01/15"), days("2029/01/16", "2029/07/15"), days("2028/07/16", "2029/01/15")],
        ),
    ],
)
def test_earlier_periods_are_adjacent(last_day: str, span: Span, expected: list[Period]) -> None:
    assert [recent_period(day(last_day).end, span, steps) for steps in range(3)] == expected


@pytest.mark.parametrize("span", [span for span in Span if span not in {Span.ALL, Span.CUSTOM}])
def test_earlier_periods_have_no_gap_or_overlap_on_any_day(span: Span) -> None:
    """うるう年を含む 2 年間の、どの日で終わっても、隣の期間とつながり、前年同期と比べられる。"""
    for offset in range(731):
        end = jst("2027/06/01 00:00") + timedelta(days=offset)
        periods = [recent_period(end, span, steps) for steps in range(5)]

        assert periods[0].end == end
        assert all(later.start == earlier.end for later, earlier in pairwise(periods))
        assert all(YEAR in available_comparisons(period) for period in periods)


@pytest.mark.parametrize(
    ("period", "steps_back", "expected"),
    [
        (day("2030/03/01"), 1, day("2030/02/28")),
        (days("2030/03/10", "2030/03/14"), 1, days("2030/03/05", "2030/03/09")),
        (days("2030/03/10", "2030/03/14"), -2, days("2030/03/20", "2030/03/24")),
        # 月の全体は、日数が違っても月の全体へ移る
        (days("2028/03/01", "2028/03/31"), 1, days("2028/02/01", "2028/02/29")),
        (days("2028/03/01", "2028/03/31"), -1, days("2028/04/01", "2028/04/30")),
        (days("2030/01/01", "2030/03/31"), 1, days("2029/10/01", "2029/12/31")),
        (days("2028/01/01", "2028/12/31"), 1, days("2027/01/01", "2027/12/31")),
        # 月末で終わっても、月の初めから始まらなければ日数で移る
        (days("2030/03/02", "2030/03/31"), 1, days("2030/01/31", "2030/03/01")),
    ],
)
def test_shifted_period_is_adjacent(period: Period, steps_back: int, expected: Period) -> None:
    assert shift_period(period, steps_back) == expected
    assert shift_period(period, 0) == period


def test_period_of_days_includes_last_day() -> None:
    assert period_of_days(date(2028, 2, 29), date(2028, 2, 29)) == day("2028/02/29")
    assert period_of_days(date(2029, 12, 31), date(2030, 1, 1)) == days("2029/12/31", "2030/01/01")
    with pytest.raises(ValueError, match="後にしてください"):
        period_of_days(date(2030, 1, 2), date(2030, 1, 1))


def test_whole_days_cover_partial_first_and_last_day() -> None:
    assert whole_days(hours("2030/01/01 05:00", "2030/01/03 14:00")) == days("2030/01/01", "2030/01/03")
    assert whole_days(day("2030/01/01")) == day("2030/01/01")
