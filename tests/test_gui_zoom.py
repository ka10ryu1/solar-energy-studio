"""拡大の範囲の計算のテスト。"""

import math

import pytest
from analytics_helpers import data, day, days, hours
from gui_helpers import steady

from solar_energy_studio.analytics.periods import Period, Unit, split_by_unit
from solar_energy_studio.gui.summary import build_visible_range
from solar_energy_studio.gui.view import build_view, total_items
from solar_energy_studio.gui.zoom import Bars, bars_from_percent, bars_from_period, parse_zoom, period_of_bars
from solar_energy_studio.models import Item

MARCH = days("2030/03/01", "2030/03/31")


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([10, 90.5, 3], (10, 90.5)),
        ([0, 100, 3], (0, 100)),
        # 計算の誤差によるはみ出しは、端にそろえる
        ([-1e-12, 100.0000001, 3], (0, 100)),
        ([50, 50, 3], (50, 50)),
    ],
)
def test_zoom_notice_is_read(args: object, expected: tuple[float, float]) -> None:
    assert parse_zoom(args, 3) == expected


@pytest.mark.parametrize(
    "args",
    [
        # 期間などを切り替える前の通知
        [10, 90, 2],
        [90, 10, 3],
        [None, 90, 3],
        [10, None, 3],
        ["10", "90", 3],
        [math.nan, 90, 3],
        [10, math.inf, 3],
        [10, 90, None],
        [10, 90],
        [10, 90, 3, 4],
        {"start": 10, "end": 90},
        None,
    ],
)
def test_unusable_zoom_notice_is_ignored(args: object) -> None:
    assert parse_zoom(args, 3) is None


@pytest.mark.parametrize(
    ("percent", "count", "expected"),
    [
        ((0, 100), 31, (0, 30)),
        # 30 等分なので、1 本は約 3.33%
        ((10, 20), 31, (3, 6)),
        ((11, 21), 31, (3, 6)),
        # ちょうど中間は、JavaScript の Math.round と同じく大きいほうへ丸める
        ((25, 75), 3, (1, 2)),
        ((0, 100), 1, (0, 0)),
    ],
)
def test_percent_is_rounded_to_bars(percent: tuple[float, float], count: int, expected: Bars) -> None:
    assert bars_from_percent(*percent, count) == expected


@pytest.mark.parametrize(
    ("unit", "zoom", "expected"),
    [
        (Unit.DAY, None, (0, 30)),
        (Unit.DAY, days("2030/03/05", "2030/03/12"), (4, 11)),
        # 3/1 は金曜。週は 2/25、3/4、3/11、3/18、3/25 から始まる
        (Unit.WEEK, days("2030/03/05", "2030/03/12"), (1, 2)),
        (Unit.WEEK, days("2030/03/04", "2030/03/17"), (1, 2)),
        (Unit.HOUR, days("2030/03/05", "2030/03/12"), (4 * 24, 12 * 24 - 1)),
        # 1 本だけになるときは、隣の棒まで広げる
        (Unit.WEEK, day("2030/03/05"), (1, 2)),
        (Unit.WEEK, day("2030/03/31"), (3, 4)),
        (Unit.DAY, hours("2030/03/05 10:00", "2030/03/05 14:00"), (4, 5)),
    ],
)
def test_dates_are_kept_when_unit_changes(unit: Unit, zoom: Period | None, expected: Bars) -> None:
    assert bars_from_period(list(split_by_unit(MARCH, unit)), zoom) == expected


@pytest.mark.parametrize(
    ("bars", "expected"),
    [
        ((0, 4), MARCH),
        # 2/25 からの週は、選択期間に入る 3/1 からの分だけが棒の値になる
        ((0, 1), days("2030/03/01", "2030/03/10")),
        ((3, 4), days("2030/03/18", "2030/03/31")),
    ],
)
def test_visible_period_excludes_days_outside_selected_period(bars: Bars, expected: Period) -> None:
    assert period_of_bars(list(split_by_unit(MARCH, Unit.WEEK)), bars, MARCH) == expected


def test_last_week_is_cut_at_end_of_selected_period() -> None:
    # 最後の週は 3/25〜3/31
    selected = days("2030/03/04", "2030/03/27")

    assert period_of_bars(list(split_by_unit(selected, Unit.WEEK)), (2, 3), selected) == days(
        "2030/03/18", "2030/03/27"
    )


@pytest.mark.parametrize("unit", [Unit.HOUR, Unit.DAY, Unit.WEEK])
def test_visible_total_equals_sum_of_visible_bars(unit: Unit) -> None:
    """3/10 は半日分の行がなく、3/12 は消費だけが欠損。どの範囲でも、合計は見えている棒の合計になる。"""
    values = data(
        steady(days("2030/02/01", "2030/03/09")),
        steady(hours("2030/03/10 12:00", "2030/03/12 00:00")),
        steady(day("2030/03/12"), consumption=None),
        steady(days("2030/03/13", "2030/04/10"), generation=450),
    )
    view = build_view(values, MARCH, unit, None)
    count = len(view.unit_periods)
    for bars in ((0, 1), (count // 4, count // 2), (count - 2, count - 1), (0, count - 1)):
        totals = total_items(values, period_of_bars(view.unit_periods, bars, MARCH))
        for item in Item:
            visible = view.series[item][bars[0] : bars[1] + 1]
            assert totals[item].total_wh == sum(bar.total_wh or 0 for bar in visible)
            assert totals[item].valued_intervals == sum(bar.valued_intervals for bar in visible)


def test_visible_range_is_described_with_available_hours() -> None:
    values = data(steady(hours("2030/03/01 00:00", "2030/03/10 12:00")))
    period = days("2030/03/09", "2030/03/10")

    visible = build_visible_range(period, MARCH, total_items(values, period))

    assert (visible.state, visible.period) == ("表示中の範囲（拡大中）", "2030/3/9〜3/10（2日間）")
    # 36 時間 × 300 Wh
    generation = visible.figures[Item.GENERATION]
    assert (generation.label, generation.value, generation.note) == ("発電量", "10.80 kWh", "データは 36/48時間")


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        (MARCH, "2030/3/1〜3/31（31日間）"),
        (hours("2030/03/05 10:00", "2030/03/05 14:00"), "2030/3/5 10:00〜14:00（4時間）"),
        (hours("2030/03/05 10:00", "2030/03/06 14:00"), "2030/3/5 10:00〜3/6 14:00（1日と4時間）"),
        (hours("2030/03/05 00:00", "2030/03/05 14:00"), "2030/3/5 00:00〜14:00（14時間）"),
        (hours("2030/03/05 10:00", "2030/03/06 00:00"), "2030/3/5 10:00〜24:00（14時間）"),
        (hours("2029/12/31 23:00", "2030/01/02 00:00"), "2029/12/31 23:00〜2030/1/1 24:00（1日と1時間）"),
    ],
)
def test_visible_hours_are_shown_at_both_ends(period: Period, expected: str) -> None:
    assert build_visible_range(period, MARCH, {}).period == expected


def test_whole_period_is_named_as_such() -> None:
    assert build_visible_range(MARCH, MARCH, {}).state == "表示中の範囲（選んだ期間の全体）"
