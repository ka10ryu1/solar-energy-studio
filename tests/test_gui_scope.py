"""期間・集計単位・比較対象の決め方のテスト。期待値は、暦と仕様の表から手で決めた。"""

import pytest
from analytics_helpers import data, day, days, hours
from gui_helpers import ALL_SHOWN, steady

from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span, Unit
from solar_energy_studio.gui.chart import build_chart
from solar_energy_studio.gui.scope import UnitProblem, find_unit_problems, recommend_unit, resolve_scope
from solar_energy_studio.gui.settings import Settings
from solar_energy_studio.gui.table import build_table
from solar_energy_studio.gui.text import describe_missing_windows, describe_unit_problems
from solar_energy_studio.gui.view import build_view
from solar_energy_studio.models import EstimatedItem, Item

HOUR, DAY, WEEK, MONTH, YEAR = Unit
# うるう日を含み、年をまたぐ 821 日間。3/31 は金曜
DATA_PERIOD = days("2026/01/01", "2028/03/31")
VALUES = data(steady(DATA_PERIOD))
CUSTOM = days("2027/12/30", "2028/01/02")

# 期間、最初の日と最後の日、選べる単位ごとの棒の数、推奨の単位、毎時 0.3 kWh の合計
CASES = [
    (Span.DAY, day("2028/03/31"), {HOUR: 24}, HOUR, 7.2),
    (Span.WEEK, days("2028/03/25", "2028/03/31"), {HOUR: 168, DAY: 7}, DAY, 50.4),
    (Span.MONTH, days("2028/03/01", "2028/03/31"), {HOUR: 744, DAY: 31, WEEK: 5}, DAY, 223.2),
    (Span.THREE_MONTHS, days("2028/01/01", "2028/03/31"), {HOUR: 2184, DAY: 91, WEEK: 14, MONTH: 3}, WEEK, 655.2),
    (Span.SIX_MONTHS, days("2027/10/01", "2028/03/31"), {DAY: 183, WEEK: 27, MONTH: 6}, WEEK, 1317.6),
    (Span.YEAR, days("2027/04/01", "2028/03/31"), {DAY: 366, WEEK: 53, MONTH: 12}, WEEK, 2635.2),
    (Span.ALL, DATA_PERIOD, {DAY: 821, WEEK: 118, MONTH: 27, YEAR: 3}, MONTH, 5911.2),
    (Span.CUSTOM, CUSTOM, {HOUR: 96, DAY: 4}, DAY, 28.8),
]


@pytest.mark.parametrize(("span", "period", "bars", "recommended", "total_kwh"), CASES)
def test_every_combination_shows_whole_period(
    span: Span, period: Period, bars: dict[Unit, int], recommended: Unit, total_kwh: float
) -> None:
    first = resolve_scope(DATA_PERIOD, Settings(span=span, custom=CUSTOM))
    assert (first.period, first.unit) == (period, recommended)
    assert set(Unit) - set(first.unit_problems) == set(bars)

    for unit, count in bars.items():
        scope = resolve_scope(DATA_PERIOD, Settings(span=span, custom=CUSTOM, units={span: unit}))
        assert (scope.period, scope.unit) == (period, unit)
        view = build_view(VALUES, scope.period, scope.unit, scope.base)
        chart = build_chart(view, ALL_SHOWN, dark=False)
        _, rows = build_table(view, ALL_SHOWN)

        assert len(chart["xAxis"][0]["data"]) == len(rows) == count
        # 棒の合計は、両端の単位が切れていても、選んだ期間の合計になる
        assert sum(bar["value"] for bar in chart["series"][0]["data"]) == pytest.approx(total_kwh)
        assert view.totals[Item.GENERATION].total_wh == round(total_kwh * 1000)


@pytest.mark.parametrize(
    ("span", "partial", "text"),
    [
        # 3/27（月）からの週は 3/31 まで、2/28 からの週は 3/1 から
        (Span.MONTH, {0: "2028/2/28〜3/5", 4: "2028/3/27〜4/2"}, ["36.00（120/168時間）", "36.00（120/168時間）"]),
        (Span.YEAR, {0: "2027/3/29〜4/4", 52: "2028/3/27〜4/2"}, ["28.80（96/168時間）", "36.00（120/168時間）"]),
    ],
)
def test_weeks_cut_by_period_show_only_hours_inside(span: Span, partial: dict[int, str], text: list[str]) -> None:
    scope = resolve_scope(DATA_PERIOD, Settings(span=span, units={span: WEEK}))
    _, rows = build_table(build_view(VALUES, scope.period, WEEK, None), ALL_SHOWN)

    assert [rows[index]["period"] for index in partial] == list(partial.values())
    assert [rows[index][Item.GENERATION] for index in partial] == text
    assert all("時間" not in row[EstimatedItem.CHARGE] for index, row in enumerate(rows) if index not in partial)


@pytest.mark.parametrize(
    ("period", "unit", "problem"),
    [
        (day("2030/01/01"), HOUR, None),
        (day("2030/01/01"), DAY, UnitProblem.TOO_LONG),
        (days("2030/01/01", "2030/01/02"), DAY, None),
        (days("2030/01/01", "2030/01/07"), WEEK, UnitProblem.TOO_LONG),
        (days("2030/01/01", "2030/01/08"), WEEK, None),
        # どの月から始めても、1 か月では選べない
        (days("2030/02/01", "2030/02/28"), MONTH, UnitProblem.TOO_LONG),
        (days("2030/01/01", "2030/01/31"), MONTH, UnitProblem.TOO_LONG),
        (days("2030/01/01", "2030/02/01"), MONTH, None),
        (days("2030/01/01", "2030/12/31"), YEAR, UnitProblem.TOO_LONG),
        (days("2028/01/01", "2028/12/31"), YEAR, UnitProblem.TOO_LONG),
        (days("2028/01/01", "2029/01/01"), YEAR, None),
        # 166 日は 3984 時間、167 日は 4008 時間
        (days("2030/01/01", "2030/06/15"), HOUR, None),
        (days("2030/01/01", "2030/06/16"), HOUR, UnitProblem.TOO_MANY_BARS),
        # 10 年分は 1 日ごとに見られる。4000 日を超えると見られない
        (days("2020/01/01", "2029/12/31"), DAY, None),
        (days("2020/01/01", "2030/12/13"), DAY, None),
        (days("2020/01/01", "2030/12/14"), DAY, UnitProblem.TOO_MANY_BARS),
    ],
)
def test_unit_is_limited_by_length_and_number_of_bars(period: Period, unit: Unit, problem: UnitProblem | None) -> None:
    assert find_unit_problems(period).get(unit) is problem


@pytest.mark.parametrize("length", [1, 2, 7, 8, 28, 31, 32, 92, 183, 366, 367, 1096, 3653, 36525])
def test_recommended_unit_can_always_be_chosen(length: int) -> None:
    start = day("2000/01/01").start
    period = Period(start, start + length * (day("2000/01/01").end - start))

    assert recommend_unit(period) not in find_unit_problems(period)


def test_short_data_changes_units_of_all_period() -> None:
    """データが 10 日分しかなければ、全期間でも月・年は選べず、時間を選べる。"""
    scope = resolve_scope(days("2030/01/01", "2030/01/10"), Settings(span=Span.ALL, units={Span.ALL: MONTH}))

    assert scope.unit is DAY
    assert set(scope.unit_problems) == {MONTH, YEAR}


def test_all_period_covers_whole_first_and_last_day() -> None:
    scope = resolve_scope(hours("2030/01/01 05:00", "2030/01/03 14:00"), Settings(span=Span.ALL))

    assert scope.period == days("2030/01/01", "2030/01/03")


def test_unit_is_remembered_for_each_span() -> None:
    units = {Span.MONTH: WEEK, Span.THREE_MONTHS: DAY}

    assert resolve_scope(DATA_PERIOD, Settings(span=Span.MONTH, units=units)).unit is WEEK
    assert resolve_scope(DATA_PERIOD, Settings(span=Span.THREE_MONTHS, units=units)).unit is DAY
    assert resolve_scope(DATA_PERIOD, Settings(span=Span.YEAR, units=units)).unit is WEEK


@pytest.mark.parametrize(
    ("span", "expected"),
    [
        (Span.DAY, set(ComparisonBase)),
        (Span.WEEK, set(ComparisonBase) - {ComparisonBase.PREVIOUS_DAY}),
        (Span.MONTH, {ComparisonBase.PREVIOUS_MONTH, ComparisonBase.PREVIOUS_YEAR}),
        (Span.THREE_MONTHS, {ComparisonBase.PREVIOUS_YEAR}),
        (Span.SIX_MONTHS, {ComparisonBase.PREVIOUS_YEAR}),
        (Span.YEAR, {ComparisonBase.PREVIOUS_YEAR}),
        (Span.ALL, set()),
    ],
)
def test_only_comparable_bases_are_offered(span: Span, expected: set[ComparisonBase]) -> None:
    scope = resolve_scope(DATA_PERIOD, Settings(span=span, base=ComparisonBase.PREVIOUS_DAY))

    assert set(scope.bases) == expected
    # 選んだ比較対象が使えなければ前年同期と比べ、それも使えなければ比べない
    if span is Span.DAY:
        assert scope.base is ComparisonBase.PREVIOUS_DAY
    else:
        assert scope.base is (ComparisonBase.PREVIOUS_YEAR if expected else None)


def test_moving_stops_at_both_ends_of_data() -> None:
    data_period = days("2030/01/15", "2030/03/31")
    scopes = [resolve_scope(data_period, Settings(span=Span.MONTH), steps) for steps in range(3)]

    assert [(scope.can_go_back, scope.can_go_forward) for scope in scopes] == [
        (True, False),
        (True, True),
        # 1/1〜1/31 には、データの最初の日が含まれる
        (False, True),
    ]
    assert scopes[2].period == days("2030/01/01", "2030/01/31")


def test_moving_stops_when_data_starts_on_first_day() -> None:
    assert not resolve_scope(days("2030/03/01", "2030/03/31"), Settings(span=Span.MONTH)).can_go_back
    assert resolve_scope(days("2030/02/28", "2030/03/31"), Settings(span=Span.MONTH)).can_go_back


def test_all_period_cannot_be_moved() -> None:
    scope = resolve_scope(DATA_PERIOD, Settings(span=Span.ALL))

    assert (scope.can_go_back, scope.can_go_forward) == (False, False)


@pytest.mark.parametrize(
    ("custom", "expected"),
    [
        (days("2027/05/01", "2027/05/10"), (True, True)),
        # データの外にある期間からは、データのあるほうへだけ移れる
        (days("2020/01/01", "2020/01/31"), (False, True)),
        (days("2040/01/01", "2040/01/31"), (True, False)),
    ],
)
def test_custom_period_can_move_only_toward_data(custom: Period, expected: tuple[bool, bool]) -> None:
    scope = resolve_scope(DATA_PERIOD, Settings(span=Span.CUSTOM, custom=custom))

    assert (scope.can_go_back, scope.can_go_forward) == expected
    assert resolve_scope(DATA_PERIOD, Settings(span=Span.CUSTOM, custom=custom), 1).period.end == custom.start


def test_reasons_are_explained_in_words() -> None:
    assert describe_unit_problems(find_unit_problems(days("2030/01/01", "2030/12/31"))) == (
        "時間は棒が多すぎる（上限 4,000 本）ため、年は期間と同じか、期間より長いため、選べません"
    )
    assert describe_unit_problems({}) is None
    assert describe_missing_windows(MONTH) == "7日平均・30日平均は、1か月ごとの表示では使えません"
    assert describe_missing_windows(DAY) is None
