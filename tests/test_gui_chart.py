"""チャートの設定と数値一覧のテスト。値は毎時の値から手で計算した。"""

import json
import re
from typing import Any

import pytest
from analytics_helpers import data, day, days, hours
from gui_helpers import ALL_SHOWN, shown, steady, view_of

from solar_energy_studio.analytics.periods import Period, Span, Unit
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.chart import CHART_HEIGHT, build_chart, count_tip_lines, set_visible_bars
from solar_energy_studio.gui.palette import DARK, LIGHT
from solar_energy_studio.gui.phone import PORTRAIT_CHART_HEIGHT
from solar_energy_studio.gui.selection import Shown
from solar_energy_studio.gui.table import build_table
from solar_energy_studio.gui.view import build_view
from solar_energy_studio.models import EstimatedItem, Item


def week_with_gaps() -> EnergyData:
    """2030/3/25（月）からの 1 週間。3/26 は半日だけ、3/27 は行がなく、3/28 は発電が 0、3/29 は消費だけが欠損。"""
    return data(
        steady(days("2029/11/01", "2030/03/25")),
        steady(hours("2030/03/26 00:00", "2030/03/26 12:00")),
        steady(day("2030/03/28"), generation=0, consumption=300, sell=0, buy=300),
        steady(day("2030/03/29"), consumption=None),
        steady(days("2030/03/30", "2030/03/31")),
    )


def series_of(option: dict[str, Any], name: str) -> dict[str, Any]:
    series: dict[str, Any] = next(series for series in option["series"] if series["name"] == name)
    return series


def values_of(option: dict[str, Any], name: str) -> list[float | None]:
    return [point["value"] for point in series_of(option, name)["data"]]


def marks_of(option: dict[str, Any], panel: int) -> dict[int, str]:
    """値がない集計単位の印を、位置と文字にして返す。"""
    marks = series_of(option, f"missing{panel}")["data"]
    return {mark["value"][0]: mark["label"]["formatter"].replace("\n", "") for mark in marks}


def week_chart(shown: Shown = ALL_SHOWN) -> dict[str, Any]:
    return build_chart(view_of(week_with_gaps(), Span.WEEK), shown, dark=False)


def test_bars_show_total_of_each_day() -> None:
    option = week_chart()

    assert option["xAxis"][0]["data"][:2] == ["2030/3/25（月）", "2030/3/26（火）"]
    assert values_of(option, "発電") == [7.2, 3.6, None, 0, 7.2, 7.2, 7.2]
    assert values_of(option, "消費") == [12, 6, None, 7.2, None, 12, 12]
    assert values_of(option, "売電") == [2.4, 1.2, None, 0, 2.4, 2.4, 2.4]
    # 買電と放電は下向きの棒にする
    assert values_of(option, "買電") == [-9.6, -4.8, None, -7.2, -9.6, -9.6, -9.6]
    assert values_of(option, "充電（推計）") == [2.4, 1.2, None, 0, None, 2.4, 2.4]
    assert values_of(option, "放電（推計）") == [0, 0, None, 0, None, 0, 0]


def test_partial_missing_and_zero_days_are_distinguished() -> None:
    option = week_chart()
    bars = series_of(option, "発電")["data"]

    assert [index for index, bar in enumerate(bars) if "itemStyle" in bar] == [1]
    assert bars[1]["itemStyle"]["decal"]["color"] == LIGHT.surface
    assert {index: bar["label"]["formatter"] for index, bar in enumerate(bars) if "label" in bar} == {3: "0"}
    assert marks_of(option, 0) == {2: "欠損", 4: "消費欠損"}
    assert marks_of(option, 1) == {2: "欠損"}
    assert marks_of(option, 2) == {2: "算出不能", 4: "算出不能"}


def test_partial_zero_is_distinguished_from_complete_zero() -> None:
    """1 週間の最後の 3 日を、半日だけのゼロ、1 日揃ったゼロ、半日だけのゼロでない値とする。"""
    readings = data(
        steady(days("2030/03/25", "2030/03/28")),
        steady(hours("2030/03/29 00:00", "2030/03/29 12:00"), generation=0, consumption=300, sell=0, buy=300),
        steady(day("2030/03/30"), generation=0, consumption=300, sell=0, buy=300),
        steady(hours("2030/03/31 00:00", "2030/03/31 12:00")),
    )
    option = build_chart(view_of(readings, Span.WEEK), ALL_SHOWN, dark=False)

    # 印は軸の側に置くため、下向きの棒では順序が逆になる
    for name, partial in (("発電", "0\n///"), ("売電", "0\n///"), ("放電（推計）", "///\n0")):
        labels = [bar["label"]["formatter"] for bar in series_of(option, name)["data"][4:6]]
        assert labels == [partial, "0"]

    assert "label" not in series_of(option, "発電")["data"][6]


def test_downward_zero_is_labeled_below_axis() -> None:
    bars = series_of(week_chart(), "放電（推計）")["data"]

    assert bars[0]["label"]["position"] == "bottom"
    assert "-0" not in json.dumps([bar["value"] for bar in bars])


def test_tooltip_texts_explain_missing_values() -> None:
    texts = [bar["text"] for bar in series_of(week_chart(), "発電")["data"]]

    assert texts == ["7.20 kWh", "3.60 kWh（12/24時間）", "欠損", "0 kWh", "7.20 kWh", "7.20 kWh", "7.20 kWh"]


def test_moving_average_needs_enough_data() -> None:
    option = week_chart()

    assert values_of(option, "発電 7日平均") == [7.2, 7.2, None, None, None, None, None]
    assert series_of(option, "発電 7日平均")["data"][2]["text"] == "算出不能"
    # 算出不能の日をまたいで、線をつながない
    assert series_of(option, "発電 7日平均")["connectNulls"] is False
    # 90 日分の窓なら、欠損は 36 時間だけで足りる
    assert None not in values_of(option, "発電 90日平均")


def test_moving_average_with_missing_data_shows_coverage() -> None:
    option = week_chart(shown(Item.GENERATION, windows={7, 30, 90}))
    _, rows = build_table(view_of(week_with_gaps(), Span.WEEK), shown(Item.GENERATION, windows={7, 90}))

    # 3/26 の 7 日間は 168 時間のうち 12 時間が欠損。割合は切り捨てる
    texts = [point["text"] for point in series_of(option, "発電 7日平均")["data"]]
    assert texts[:3] == ["7.20 kWh", "7.20 kWh（92.8%）", "算出不能"]
    # 3/27 の 90 日間は 2160 時間のうち 36 時間が欠損
    assert series_of(option, "発電 90日平均")["data"][2]["text"] == "7.20 kWh（98.3%）"
    # 3/30 は、棒には欠損がないが、30 日間は 720 時間のうち 36 時間が欠損
    assert series_of(option, "発電")["data"][5]["text"] == "7.20 kWh"
    assert series_of(option, "発電 30日平均")["data"][5]["text"].endswith("（95.0%）")
    assert [tuple(row.values()) for row in rows[:3]] == [
        ("2030/3/25（月）", "2030年\n3/25 月", "7.20", "7.20", "7.20"),
        ("2030/3/26（火）", "2030年\n3/26 火", "3.60（12/24時間）", "7.20（92.8%）", "7.20（99.4%）"),
        ("2030/3/27（水）", "2030年\n3/27 水", "欠損", "算出不能", "7.20（98.3%）"),
    ]


def test_moving_averages_are_distinguished_by_line_type() -> None:
    option = week_chart()

    types = [series_of(option, f"発電 {days}日平均")["lineStyle"]["type"] for days in (7, 30, 90)]
    assert len(set(types)) == 3


def test_hidden_items_and_their_averages_are_not_selected() -> None:
    option = week_chart(shown(Item.GENERATION, Item.BUY, windows={30}))

    assert {name for name, selected in option["legend"]["selected"].items() if selected} == {
        "発電",
        "発電 30日平均",
        "買電",
    }
    # 隠している消費だけが欠損した日には、印を付けない
    assert marks_of(option, 0) == {2: "欠損"}
    assert marks_of(option, 2) == {}


def test_series_do_not_depend_on_selection_or_period() -> None:
    # NiceGUI は系列の数が同じなら上書きするため、同じ位置の系列が入れ替わらないこと
    names = [series["name"] for series in week_chart()["series"]]
    year = build_chart(view_of(week_with_gaps(), Span.YEAR), shown(), dark=True)

    assert [series["name"] for series in year["series"]] == names


def test_dark_and_light_use_different_colors() -> None:
    view = view_of(week_with_gaps(), Span.WEEK)
    light, dark = (build_chart(view, ALL_SHOWN, dark=dark) for dark in (False, True))

    assert light["title"][0]["textStyle"]["color"] == LIGHT.text
    assert dark["title"][0]["textStyle"]["color"] == DARK.text
    assert series_of(dark, "発電")["itemStyle"]["color"] == DARK.items[Item.GENERATION]


def test_panels_share_time_axis() -> None:
    option = week_chart()

    assert len(option["xAxis"]) == 3
    assert len({tuple(axis["data"]) for axis in option["xAxis"]}) == 1
    assert option["axisPointer"]["link"] == [{"xAxisIndex": "all"}]


def test_charge_and_discharge_are_marked_as_estimates() -> None:
    option = week_chart()

    assert "推計" in option["title"][2]["text"]
    columns, _ = build_table(view_of(week_with_gaps(), Span.WEEK), shown(*EstimatedItem))
    assert [column["label"] for column in columns] == ["期間", "充電（推計）", "放電（推計）"]


@pytest.mark.parametrize("span", [span for span in Span if span is not Span.CUSTOM])
def test_table_shows_same_values_as_chart(span: Span) -> None:
    view = view_of(week_with_gaps(), span)
    option = build_chart(view, ALL_SHOWN, dark=False)
    columns, rows = build_table(view, ALL_SHOWN)

    assert [row["period"] for row in rows] == option["xAxis"][0]["data"]
    assert len(columns) == 13
    for column in columns[1:]:
        points = series_of(option, column["label"])["data"]
        cells = [row[column["name"]] for row in rows]
        assert cells == [point["text"].replace(" kWh", "") for point in points]
        for cell, point in zip(cells, points, strict=True):
            if point["value"] is None:
                assert cell in {"欠損", "データなし", "算出不能"}
            else:
                assert float(cell.split("（")[0].replace(",", "")) == pytest.approx(abs(point["value"]), abs=0.005)


def test_table_shows_missing_partial_and_zero() -> None:
    _, rows = build_table(view_of(week_with_gaps(), Span.WEEK), shown(Item.GENERATION, EstimatedItem.CHARGE))

    assert [tuple(row.values()) for row in rows[:5]] == [
        ("2030/3/25（月）", "2030年\n3/25 月", "7.20", "2.40"),
        ("2030/3/26（火）", "2030年\n3/26 火", "3.60（12/24時間）", "1.20（12/24時間）"),
        ("2030/3/27（水）", "2030年\n3/27 水", "欠損", "算出不能"),
        ("2030/3/28（木）", "2030年\n3/28 木", "0", "0"),
        ("2030/3/29（金）", "2030年\n3/29 金", "7.20", "算出不能"),
    ]


def test_table_without_items_has_only_periods() -> None:
    columns, rows = build_table(view_of(week_with_gaps(), Span.WEEK), shown())

    assert [column["name"] for column in columns] == ["period"]
    assert len(rows) == 7


def test_year_is_aggregated_by_week() -> None:
    view = view_of(week_with_gaps(), Span.YEAR)
    _, rows = build_table(view, shown(Item.GENERATION))

    # データを取り始める前の週は、欠損と区別する。途中の週には、揃っている時間を添える
    assert rows[0] == {"period": "2029/3/26〜4/1", "short_period": "2029/3/26\n〜4/1", "generation": "データなし"}
    assert rows[-2] == {"period": "2030/3/18〜3/24", "short_period": "2030/3/18\n〜3/24", "generation": "50.40"}
    assert rows[-1] == {
        "period": "2030/3/25〜3/31",
        "short_period": "2030/3/25\n〜3/31",
        "generation": "32.40（132/168時間）",
    }


def test_upward_and_downward_bars_share_position_without_stacking() -> None:
    """積み上げると、下向きの項目の 0 が上向きの棒の先に積まれ、「0」の文字が軸から離れる。"""
    option = week_chart()

    for name in ("売電", "買電", "充電（推計）", "放電（推計）"):
        assert "stack" not in series_of(option, name)
        assert series_of(option, name)["barGap"] == "-100%"


def test_hidden_items_send_no_values() -> None:
    option = week_chart(shown(Item.CONSUMPTION, windows={7}))

    assert {series["name"] for series in option["series"] if series["data"]} == {"消費", "消費 7日平均", "missing0"}


def test_zero_labels_can_be_omitted_without_changing_values() -> None:
    view = view_of(week_with_gaps(), Span.WEEK)
    option = build_chart(view, ALL_SHOWN, dark=False, labels_zeros=False)

    assert not any("label" in bar for name in ("発電", "放電（推計）") for bar in series_of(option, name)["data"])
    assert values_of(option, "発電") == values_of(week_chart(), "発電")
    # 欠損の印は、棒の数によらず付ける
    assert marks_of(option, 0) == {2: "欠損", 4: "消費欠損"}


def test_bars_without_data_have_short_reason() -> None:
    option = build_chart(view_of(week_with_gaps(), Span.YEAR), ALL_SHOWN, dark=False)

    assert marks_of(option, 1)[0] == "なし"
    assert series_of(option, "売電")["data"][0]["text"] == "データなし"


def test_every_panel_is_zoomed_together() -> None:
    option = week_chart()

    assert [(zoom["type"], zoom["xAxisIndex"]) for zoom in option["dataZoom"]] == [
        ("inside", [0, 1, 2]),
        ("slider", [0, 1, 2]),
    ]
    # 縦の指の動きを、チャートで止めない
    assert option["dataZoom"][0]["preventDefaultMouseMove"] is False
    # 1 本だけまでは拡大しない（番号の差が 1 なら 2 本）
    assert [zoom["minValueSpan"] for zoom in option["dataZoom"]] == [1, 1]
    # 0 を除いて拡大する設定（scale）にしていないため、縦軸には必ず 0 が入る
    assert all("scale" not in axis for axis in option["yAxis"])


def test_visible_bars_are_set_and_removed() -> None:
    option = week_chart()
    assert all("startValue" not in zoom for zoom in option["dataZoom"])

    set_visible_bars(option, (2, 5))
    assert [(zoom["startValue"], zoom["endValue"]) for zoom in option["dataZoom"]] == [(2, 5), (2, 5)]

    set_visible_bars(option, None)
    assert all("startValue" not in zoom and "endValue" not in zoom for zoom in option["dataZoom"])


@pytest.mark.parametrize(
    ("period", "unit", "expected"),
    [
        (day("2030/03/25"), Unit.HOUR, "00:00"),
        (days("2030/03/25", "2030/03/31"), Unit.HOUR, "3/25 00:00"),
        (days("2030/03/25", "2030/03/31"), Unit.DAY, "3/25"),
        (days("2029/04/01", "2030/03/31"), Unit.WEEK, "3/26"),
        # 1 年より長ければ、年も書く
        (days("2028/01/01", "2028/12/31"), Unit.DAY, "1/1"),
        (days("2029/03/30", "2030/03/31"), Unit.DAY, "2029/3/30"),
        (days("2029/03/30", "2030/03/31"), Unit.WEEK, "2029/3/26"),
        (days("2029/03/30", "2030/03/31"), Unit.MONTH, "2029年3月"),
        (days("2029/03/30", "2030/03/31"), Unit.YEAR, "2029年"),
    ],
)
def test_axis_label_is_short_but_unambiguous(period: Period, unit: Unit, expected: str) -> None:
    axis = build_chart(build_view(week_with_gaps(), period, unit, None), ALL_SHOWN, dark=False)["xAxis"][0]

    assert format_axis_label(axis["axisLabel"][":formatter"], axis["data"][0]) == expected


def format_axis_label(formatter: str, value: str) -> str:
    """目盛りの書式を、JavaScript を動かさずに確かめる。使っている形は、そのまま返すか、replace 1 回だけ。"""
    if formatter == "(value) => value":
        return value

    match = re.fullmatch(r"\(value\) => value\.replace\(/(.*)/, '(.*)'\)", formatter)
    assert match is not None
    pattern, replacement = match.groups()
    return re.sub(pattern.replace(r"\/", "/"), re.sub(r"\$(\d)", r"\\\1", replacement), value, count=1)


@pytest.mark.parametrize(
    ("period", "unit", "expected"),
    [
        (day("2030/03/25"), Unit.HOUR, "2030/3/25\n月 00:00〜"),
        (day("2030/03/25"), Unit.DAY, "2030年\n3/25 月"),
        (day("2030/03/25"), Unit.WEEK, "2030/3/25\n〜3/31"),
        # 年をまたぐ週は、両方の年を書く
        (day("2029/12/31"), Unit.WEEK, "2029/12/31\n〜2030/1/6"),
        (day("2030/03/25"), Unit.MONTH, "2030年\n3月"),
        (day("2030/03/25"), Unit.YEAR, "2030年"),
    ],
)
def test_short_period_in_table_always_has_year(period: Period, unit: Unit, expected: str) -> None:
    _, rows = build_table(build_view(week_with_gaps(), period, unit, None), ALL_SHOWN)

    assert rows[0]["short_period"] == expected


def layout_for(option: dict[str, Any], height: int) -> dict[str, Any]:
    """グラフの高さから、ECharts が選ぶ配置を返す。条件に合うものがなければ、条件のないものを使う。"""
    matched: list[dict[str, Any]] = [
        media["option"]
        for media in option["media"]
        if "query" in media and media["query"].get("minHeight", 0) <= height <= media["query"]["maxHeight"]
    ]
    defaults = [media["option"] for media in option["media"] if "query" not in media]
    (layout,) = matched or defaults
    return layout


def pixels(value: int | str, height: int) -> float:
    return float(value.removesuffix("%")) / 100 * height if isinstance(value, str) else value


# 271 は、667x331 の画面（4.7 インチの iPhone の横向きを想定）で、値の欄を除いたグラフの高さ
@pytest.mark.parametrize("height", [CHART_HEIGHT, PORTRAIT_CHART_HEIGHT, 271, 288, 388])
def test_panels_fit_in_chart_without_overlap_at_every_size(height: int) -> None:
    layout = layout_for(week_chart(), height)

    slider = layout["dataZoom"][1]
    grids = [(pixels(grid["top"], height), pixels(grid["height"], height)) for grid in layout["grid"]]
    titles = [pixels(title["top"], height) for title in layout["title"]]
    dates = [axis["axisLabel"]["show"] for axis in layout["xAxis"]]
    ends = [top + size + (18 if has_date else 0) for (top, size), has_date in zip(grids, dates, strict=True)]
    assert dates[-1] is True
    assert ends[-1] <= height - slider["bottom"] - slider["height"] + 1
    for end, title in zip(ends, titles[1:], strict=False):
        assert end <= title

    for title, (top, _) in zip(titles, grids, strict=True):
        assert title + 16 <= top


@pytest.mark.parametrize(
    ("height", "expected"),
    [(CHART_HEIGHT, [True] * 3), (PORTRAIT_CHART_HEIGHT, [True] * 3), (388, [False, False, True])],
)
def test_dates_are_omitted_from_upper_panels_only_in_low_chart(height: int, expected: list[bool]) -> None:
    layout = layout_for(week_chart(), height)

    assert [axis["axisLabel"]["show"] for axis in layout["xAxis"]] == expected


def test_wide_layout_is_same_as_base_option() -> None:
    """PC の窓を狭めてから戻したとき、元の配置に戻る。"""
    option = week_chart()
    wide = layout_for(option, CHART_HEIGHT)

    assert [title["top"] for title in wide["title"]] == [title["top"] for title in option["title"]]
    assert wide["grid"] == [{"top": grid["top"], "height": grid["height"]} for grid in option["grid"]]
    slider = option["dataZoom"][1]
    assert wide["dataZoom"][1] == {"bottom": slider["bottom"], "height": slider["height"]}


@pytest.mark.parametrize("gap", [-20, -1, 1, 20])
def test_layout_does_not_change_with_rounded_heights(gap: int) -> None:
    """ブラウザの表示倍率で、高さが少し変わっても、PC は PC の、縦向きは縦向きの配置のままにする。"""
    option = week_chart()

    for height in (CHART_HEIGHT, PORTRAIT_CHART_HEIGHT):
        assert layout_for(option, height + gap) == layout_for(option, height)

    assert layout_for(option, CHART_HEIGHT) != layout_for(option, PORTRAIT_CHART_HEIGHT)


@pytest.mark.parametrize(("height", "expected"), [(CHART_HEIGHT, False), (PORTRAIT_CHART_HEIGHT, True), (288, True)])
def test_many_bars_are_drawn_together_only_on_phone(height: int, expected: bool) -> None:
    option = week_chart()

    for series, change in zip(option["series"], layout_for(option, height)["series"], strict=True):
        # 印と線は変えない。棒は、まとめて描くときも間引かない
        assert change == (
            {"large": expected, "largeThreshold": 400, "progressive": 0} if series["type"] == "bar" else {}
        )
        assert "sampling" not in series


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        (ALL_SHOWN, 1 + 6),
        (shown(*Item, *EstimatedItem), 1 + 3),
        (shown(Item.GENERATION, Item.SELL, Item.BUY, windows={7}), 1 + 2),
        # 売電の移動平均はない
        (shown(Item.SELL, windows={7, 30}), 1 + 1),
        (shown(), 1),
    ],
)
def test_space_for_touched_values_follows_shown_items(choice: Shown, expected: int) -> None:
    assert count_tip_lines(choice) == expected
