"""集計結果から、ECharts の設定を作る。"""

from collections.abc import Sequence
from typing import Any

from solar_energy_studio.analytics.metrics import MovingAverage
from solar_energy_studio.analytics.totals import EnergyTotal
from solar_energy_studio.gui.palette import DARK, LIGHT, LINE_STYLES, Palette
from solar_energy_studio.gui.selection import Shown
from solar_energy_studio.gui.text import (
    ITEM_LABELS,
    UNIT_LABELS,
    average_name,
    format_average,
    format_total,
    format_unit_period,
    is_complete,
    missing_label,
)
from solar_energy_studio.gui.view import DashboardView
from solar_energy_studio.models import EnergyItem, EstimatedItem, Item, to_kwh

CHART_HEIGHT = 596

# 縦に並べる 3 つの枠。下の 2 つは、前の項目を上向き、後の項目を下向きの棒にする
_PANELS: tuple[tuple[EnergyItem, EnergyItem], ...] = (
    (Item.GENERATION, Item.CONSUMPTION),
    (Item.SELL, Item.BUY),
    (EstimatedItem.CHARGE, EstimatedItem.DISCHARGE),
)
_DOWNWARD = frozenset({Item.BUY, EstimatedItem.DISCHARGE})
# 枠ごとの、上端の位置と高さ
_GRIDS = ((26, 246), (330, 92), (478, 92))

# 一部だけの合計が 0 のときに「0」へ添える印。高さのない棒には、斜線を描けない
_PARTIAL_MARK = "///"

# 期間と、項目ごとに Python で作った文字列を並べる。文字列がない点（欠損の印）は除く
_TOOLTIP_FORMATTER = (
    "(points) => [points[0].axisValue].concat(points.filter((p) => p.data && p.data.text)"
    ".map((p) => p.marker + p.seriesName + '：' + p.data.text)).join('<br>')"
)
# 「2026/12/5（土）」や「2026/11/30〜12/6」から、始まりの月日だけを取り出す
_DATE_FORMATTER = r"(value) => value.replace(/^\d+\/(\d+\/\d+).*$/, '$1')"
_ABSOLUTE_FORMATTER = "(value) => Math.abs(value).toLocaleString()"


def build_chart(view: DashboardView, shown: Shown, *, dark: bool) -> dict[str, Any]:
    """ECharts の設定を返す。

    NiceGUI は、系列の数が同じなら前回の設定に上書きする。前の系列が残らないよう、
    隠す項目も含めて系列の構成を一定にする。
    """
    palette = DARK if dark else LIGHT
    series: list[dict[str, Any]] = []
    for panel, items in enumerate(_PANELS):
        series += [_bars(view.series[item], panel, palette) for item in items]
        series.append(_missing_marks([view.series[item] for item in items if shown.has(item)], panel, palette))

    series += [_average_line(averages, days, palette) for (_, days), averages in view.averages.items()]
    selected = {ITEM_LABELS[item]: shown.has(item) for item in view.series}
    selected |= {average_name(item, days): shown.has_average(item, days) for item, days in view.averages}
    return {
        "animation": False,
        "backgroundColor": "transparent",
        # 凡例は画面のチェックボックスが兼ねる。ここでは系列の表示・非表示の切り替えだけに使う
        "legend": {"show": False, "selected": selected},
        "title": [_title(text, top, palette) for text, (top, _) in zip(_titles(view), _GRIDS, strict=True)],
        "tooltip": {
            "trigger": "axis",
            "confine": True,
            "axisPointer": {"type": "shadow"},
            "backgroundColor": palette.surface,
            "borderColor": palette.muted,
            "textStyle": {"color": palette.text, "fontSize": 12},
            ":formatter": _TOOLTIP_FORMATTER,
        },
        "axisPointer": {"link": [{"xAxisIndex": "all"}]},
        "grid": [{"left": 40, "right": 4, "top": top, "height": height} for top, height in _GRIDS],
        "xAxis": [_period_axis(view, panel, palette) for panel in range(len(_PANELS))],
        "yAxis": [_energy_axis(panel, palette) for panel in range(len(_PANELS))],
        "series": series,
    }


def _titles(view: DashboardView) -> tuple[str, str, str]:
    return (
        f"発電・消費（kWh、{UNIT_LABELS[view.unit]}）",
        "売電 ↑・買電 ↓（kWh）",
        "充電 ↑・放電 ↓（kWh、推計）",
    )


def _title(text: str, grid_top: int, palette: Palette) -> dict[str, Any]:
    style = {"color": palette.text, "fontSize": 13, "fontWeight": "bold"}
    return {"text": text, "left": 0, "top": grid_top - 26, "padding": 0, "textStyle": style}


def _period_axis(view: DashboardView, panel: int, palette: Palette) -> dict[str, Any]:
    return {
        "type": "category",
        "gridIndex": panel,
        "data": [format_unit_period(period, view.unit) for period in view.unit_periods],
        "axisTick": {"show": False},
        "axisLine": {"lineStyle": {"color": palette.muted}},
        "axisLabel": {"color": palette.muted, "hideOverlap": True, ":formatter": _DATE_FORMATTER},
    }


def _energy_axis(panel: int, palette: Palette) -> dict[str, Any]:
    return {
        "type": "value",
        "gridIndex": panel,
        "splitNumber": 5 if panel == 0 else 2,
        "axisLabel": {"color": palette.muted, ":formatter": _ABSOLUTE_FORMATTER},
        "splitLine": {"lineStyle": {"color": palette.grid}},
    }


def _bars(totals: Sequence[EnergyTotal], panel: int, palette: Palette) -> dict[str, Any]:
    item = totals[0].item
    is_downward = item in _DOWNWARD
    bars: dict[str, Any] = {
        "type": "bar",
        "name": ITEM_LABELS[item],
        "xAxisIndex": panel,
        "yAxisIndex": panel,
        "barMaxWidth": 24,
        "barGap": "10%",
        "barCategoryGap": "25%",
        "itemStyle": {"color": palette.items[item], "borderRadius": [0, 0, 2, 2] if is_downward else [2, 2, 0, 0]},
        "data": [_bar(total, is_downward=is_downward, palette=palette) for total in totals],
    }
    if panel > 0:
        # 上向きと下向きの棒を、同じ位置にそろえる
        bars["stack"] = f"panel{panel}"

    return bars


def _bar(total: EnergyTotal, *, is_downward: bool, palette: Palette) -> dict[str, Any]:
    if total.total_wh is None:
        return {"value": None, "text": format_total(total)}

    kwh = to_kwh(total.total_wh)
    bar: dict[str, Any] = {"value": -kwh if is_downward and kwh else kwh, "text": format_total(total, " kWh")}
    if total.total_wh == 0:
        # 高さのない棒は、値がない場合と見分けられないため「0」と書く
        lines = ["0"] if is_complete(total) else ["0", _PARTIAL_MARK]
        bar["label"] = {
            "show": True,
            "position": "bottom" if is_downward else "top",
            "distance": 1,
            # 印は、どちらの向きでも軸の側に置く
            "formatter": "\n".join(reversed(lines) if is_downward else lines),
            # 印は小さいため、揃ったゼロより目立たせる
            "color": palette.muted if is_complete(total) else palette.text,
            "fontWeight": "normal" if is_complete(total) else "bold",
            "fontSize": 10,
            "lineHeight": 10,
        }

    if not is_complete(total):
        stripes = {"symbol": "rect", "dashArrayX": [1, 0], "dashArrayY": [2, 3], "rotation": -0.785}
        bar["itemStyle"] = {"decal": stripes | {"color": palette.surface}}

    return bar


def _missing_marks(shown_series: Sequence[Sequence[EnergyTotal]], panel: int, palette: Palette) -> dict[str, Any]:
    """値がない集計単位に付ける、× 印と縦書きの理由。枠の中の一部の項目だけなら、項目名も書く。"""
    marks = []
    for index, totals in enumerate(zip(*shown_series, strict=True)):
        missing = [total for total in totals if total.total_wh is None]
        if missing:
            names = "" if len(missing) == len(totals) else "".join(ITEM_LABELS[total.item][:2] for total in missing)
            reason = "\n".join(names + missing_label(missing[0]))
            marks.append({"value": [index, 0], "label": {"formatter": reason}})

    return {
        "type": "scatter",
        "name": f"missing{panel}",
        "xAxisIndex": panel,
        "yAxisIndex": panel,
        "symbol": "path://M0,1 L1,0 L5,4 L9,0 L10,1 L6,5 L10,9 L9,10 L5,6 L1,10 L0,9 L4,5 Z",
        "symbolSize": 8,
        "itemStyle": {"color": palette.text},
        "label": {"show": True, "position": "top", "color": palette.text, "fontSize": 10, "lineHeight": 11},
        "labelLayout": {"hideOverlap": True},
        "z": 6,
        "data": marks,
    }


def _average_line(averages: Sequence[MovingAverage], days: int, palette: Palette) -> dict[str, Any]:
    item = averages[0].item
    color = palette.lines[item]
    return {
        "type": "line",
        "name": average_name(item, days),
        "xAxisIndex": 0,
        "yAxisIndex": 0,
        "showSymbol": False,
        # 算出不能の区間は、線をつながない
        "connectNulls": False,
        "lineStyle": {"color": color, "width": 2, "type": LINE_STYLES[days]},
        "itemStyle": {"color": color},
        "z": 5,
        "data": [
            {"value": None, "text": format_average(average)}
            if average.mean_wh is None
            else {"value": to_kwh(average.mean_wh), "text": f"{format_average(average)} kWh"}
            for average in averages
        ],
    }
