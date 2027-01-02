"""集計結果から、ECharts の設定を作る。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from solar_energy_studio.analytics.metrics import MovingAverage
from solar_energy_studio.analytics.periods import LONGEST_UNIT, Unit
from solar_energy_studio.analytics.totals import EnergyTotal
from solar_energy_studio.gui.palette import DARK, LIGHT, LINE_STYLES, Palette
from solar_energy_studio.gui.phone import PHONE_QUERY, PORTRAIT_CHART_HEIGHT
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
from solar_energy_studio.gui.view import AVERAGED_ITEMS, DashboardView
from solar_energy_studio.gui.zoom import MIN_VISIBLE_BARS, Bars
from solar_energy_studio.models import EnergyItem, EstimatedItem, Item, to_kwh

CHART_HEIGHT = 640

# 縦に並べる 3 つの枠。下の 2 つは、前の項目を上向き、後の項目を下向きの棒にする
_PANELS: tuple[tuple[EnergyItem, EnergyItem], ...] = (
    (Item.GENERATION, Item.CONSUMPTION),
    (Item.SELL, Item.BUY),
    (EstimatedItem.CHARGE, EstimatedItem.DISCHARGE),
)
_DOWNWARD = frozenset({Item.BUY, EstimatedItem.DISCHARGE})


@dataclass(frozen=True, slots=True)
class _Layout:
    """画面の大きさごとの、グラフの中の配置。数は px、文字列はグラフの高さに対する割合。

    Attributes:
        titles: 枠ごとの、見出しの上端。
        grids: 枠ごとの、上端の位置と高さ。
        dates: 枠ごとの、横軸の日付を書くか。
        slider: 下の帯の、下端からの距離と高さ。
    """

    titles: tuple[int | str, ...]
    grids: tuple[tuple[int | str, int | str], ...]
    dates: tuple[bool, ...]
    slider: tuple[int, int]


_WIDE = _Layout((0, 304, 452), ((26, 246), (330, 92), (478, 92)), (True, True, True), (6, 28))
# 最初の枠がスクロールせずに見えるよう、高さを詰める。帯は、指でつかめる高さにする
_PORTRAIT = _Layout((0, 246, 366), ((22, 196), (268, 72), (388, 72)), (True, True, True), (2, 44))
# 横向きのスマートフォンでは、画面の高さに 3 つの枠を収めるため、日付は一番下にだけ書く
_LANDSCAPE = _Layout(
    ("0%", "42.5%", "65%"), (("7.5%", "33%"), ("50%", "12.5%"), ("72.5%", "12%")), (False, False, True), (0, 24)
)
# 配置を選ぶ、グラフの高さの上限。縦向きと PC の高さは決まっているため、表示倍率の端数で変わらないよう、間を空ける
_LANDSCAPE_MAX_HEIGHT = PORTRAIT_CHART_HEIGHT - 32
_PORTRAIT_MAX_HEIGHT = (PORTRAIT_CHART_HEIGHT + CHART_HEIGHT) // 2
# スマートフォンで棒をまとめて描く、見えている棒の数。まとめると、一部だけの合計の斜線は描けない。これだけ多いと、
# 縦向きの画面では棒 1 本が 1 px に満たず、もともと見えない。横向きでは 1〜2 px になるため、斜線を省くことを
# 画面の記号の説明に書く。拡大して減れば、1 本ずつ描く
_BATCHED_BARS = 400
_AXES = list(range(len(_PANELS)))

# 一部だけの合計が 0 のときに「0」へ添える印。高さのない棒には、斜線を描けない
_PARTIAL_MARK = "///"

# 期間と、項目ごとに Python で作った文字列を並べる。文字列がない点（欠損の印）は除く。
# スマートフォンの画面では、決まった欄（phone.py）に 2 列で並べるため、共通の単位を期間の横にだけ書く。
# ECharts は触れた枠の項目を先に並べるため、いつも同じ順に並べ直す
_TOOLTIP_FORMATTER = f"""(points) => {{
  const period = points[0].axisValue;
  const values = points.filter((p) => p.data && p.data.text);
  if (!matchMedia('{PHONE_QUERY}').matches)
    return [period].concat(values.map((p) => p.marker + p.seriesName + '：' + p.data.text)).join('<br>');
  values.sort((a, b) => a.seriesIndex - b.seriesIndex);
  const cells = values.map((p) => `<span>${{p.marker}}${{p.seriesName}} ${{p.data.text.replace(' kWh', '')}}</span>`);
  return [`<span><b>${{period}}</b>（kWh）</span>`].concat(cells).join('');
}}"""
# 「2026/12/5（土）」や「2026/11/30〜12/6」、「2026/12/5（土）13:00〜14:00」から、目盛りに要る部分だけを取り出す
_TIME_FORMATTER = "(value) => value.replace(/^.*）(.*)〜.*$/, '$1')"
_DATE_TIME_FORMATTER = r"(value) => value.replace(/^\d+\/(\d+\/\d+)（.）(.*)〜.*$/, '$1 $2')"
_DATE_FORMATTER = r"(value) => value.replace(/^\d+\/(\d+\/\d+).*$/, '$1')"
_FULL_DATE_FORMATTER = r"(value) => value.replace(/^(\d+\/\d+\/\d+).*$/, '$1')"
_AS_IS_FORMATTER = "(value) => value"
_ABSOLUTE_FORMATTER = "(value) => Math.abs(value).toLocaleString()"

# 触れたときの値と、縦の線を消す命令。hideTip だけでは、線が残る
HIDE_TIP_ACTIONS: tuple[dict[str, str], ...] = (
    {"type": "hideTip"},
    {"type": "updateAxisPointer", "currTrigger": "leave"},
)
# 指で動かす間は、値が出直し続ける。範囲の最後の通知からこれだけ過ぎたら、終わったとみなす
_GESTURE_END_MILLISECONDS = 150


def build_chart(
    view: DashboardView, shown: Shown, *, dark: bool, epoch: int = 0, labels_zeros: bool = True
) -> dict[str, Any]:
    """ECharts の設定を返す。表示範囲は含めない（`set_visible_bars` で加える）。

    NiceGUI は、系列の数が同じなら前回の設定に上書きする。前の系列が残らないよう、
    隠す項目も含めて系列の構成を一定にする。隠す項目の値は、転送と描画を減らすため空にする。

    Args:
        view: 集計結果。
        shown: 表示する項目。
        dark: 暗い表示にするか。
        epoch: 横軸か表示範囲を変えるたびに増える番号。ECharts は使わず、拡大の通知に付けて送り返す。
        labels_zeros: 値が 0 の棒の位置に「0」と書くか。
    """
    palette = DARK if dark else LIGHT
    series: list[dict[str, Any]] = []
    for panel, items in enumerate(_PANELS):
        for item in items:
            bars = _bars(item, view.series[item] if shown.has(item) else (), panel, palette)
            if labels_zeros:
                _label_zeros(bars["data"], view.series[item], is_downward=item in _DOWNWARD, palette=palette)

            series.append(bars)

        series.append(_missing_marks([view.series[item] for item in items if shown.has(item)], panel, palette))

    series += [
        _average_line(item, days, averages if shown.has_average(item, days) else (), palette)
        for (item, days), averages in view.averages.items()
    ]
    selected = {ITEM_LABELS[item]: shown.has(item) for item in view.series}
    selected |= {average_name(item, days): shown.has_average(item, days) for item, days in view.averages}
    return {
        "epoch": epoch,
        "animation": False,
        "backgroundColor": "transparent",
        # 凡例は画面のチェックボックスが兼ねる。ここでは系列の表示・非表示の切り替えだけに使う
        "legend": {"show": False, "selected": selected},
        "title": [_title(text, top, palette) for text, top in zip(_titles(view), _WIDE.titles, strict=True)],
        "tooltip": {
            "trigger": "axis",
            "confine": True,
            "className": "ses-tooltip",
            # 棒が 1 px に満たないほど多くても見えるよう、棒の幅の影ではなく線にする
            "axisPointer": {"type": "line", "lineStyle": {"color": palette.muted, "type": "solid"}},
            "backgroundColor": palette.surface,
            "borderColor": palette.muted,
            "textStyle": {"color": palette.text, "fontSize": 12},
            ":formatter": _TOOLTIP_FORMATTER,
        },
        "axisPointer": {"link": [{"xAxisIndex": "all"}]},
        "grid": [{"left": 40, "right": 4, "top": top, "height": height} for top, height in _WIDE.grids],
        "xAxis": [_period_axis(view, panel, palette) for panel in _AXES],
        "yAxis": [_energy_axis(panel, palette) for panel in _AXES],
        "dataZoom": _zooms(palette),
        "series": series,
        # 画面の大きさは Python では分からないため、ECharts に選ばせる。最後は、どれにも当てはまらないときに使う。
        # PC の窓を狭めてから戻したときに、元の配置に戻すために要る
        "media": [
            {"query": {"maxHeight": _LANDSCAPE_MAX_HEIGHT}, "option": _arrange(_LANDSCAPE, series)},
            {
                "query": {"minHeight": _LANDSCAPE_MAX_HEIGHT + 1, "maxHeight": _PORTRAIT_MAX_HEIGHT},
                "option": _arrange(_PORTRAIT, series),
            },
            {"option": _arrange(_WIDE, series)},
        ],
    }


def build_zoom_handler(element_id: int) -> str:
    """拡大の通知から、始まりと終わりの割合、描いた設定の epoch だけを Python に送る JavaScript を返す。"""
    # 通知の形は、ホイールとドラッグ（batch の中）と、下の帯とで違う
    # 範囲が変わったら、スマートフォンの画面では触れたときの値を消す。ECharts は範囲の変更を間引いて後から当てるため、
    # 指を離した後に範囲が動くと、前の範囲での日付と、新しい範囲での値が並んで残る
    return (
        "(event) => { const zoom = event.batch?.[0] ?? event;"
        f" const element = getElement({element_id});"
        " emit(zoom.start, zoom.end, element.options.epoch);"
        f" if (!matchMedia('{PHONE_QUERY}').matches) return;"
        " clearTimeout(element.tipTimer);"
        " element.tipTimer = setTimeout(() => "
        f"{[dict(action) for action in HIDE_TIP_ACTIONS]}.forEach((action) => element.chart?.dispatchAction(action)),"
        f" event.batch ? {_GESTURE_END_MILLISECONDS} : 0); }}"
    )


def count_tip_lines(shown: Shown) -> int:
    """スマートフォンの画面で、触れたときの値に空ける行の数を返す。期間の 1 行と、2 列に並べた値の行。"""
    values = len(shown.items) + sum(shown.has_average(item, days) for item in AVERAGED_ITEMS for days in shown.windows)
    return 1 + (values + 1) // 2


def set_visible_bars(option: dict[str, Any], bars: Bars | None) -> None:
    """表示範囲を設定に加える。None なら取り除き、ブラウザで表示中の範囲をそのまま使わせる。"""
    for zoom in option["dataZoom"]:
        zoom.pop("startValue", None)
        zoom.pop("endValue", None)
        if bars is not None:
            zoom["startValue"], zoom["endValue"] = bars


def _zooms(palette: Palette) -> list[dict[str, Any]]:
    # 縦軸は、既定の filterMode により、表示範囲の値だけから決まる。棒グラフなので 0 は必ず含まれる
    common = {"xAxisIndex": _AXES, "minValueSpan": MIN_VISIBLE_BARS - 1}
    return [
        # 既定では、チャートの上から始めた縦スワイプも止め、ページをスクロールできなくなる
        common | {"type": "inside", "preventDefaultMouseMove": False},
        common
        | {
            "type": "slider",
            "left": 40,
            "right": 12,
            "bottom": _WIDE.slider[0],
            "height": _WIDE.slider[1],
            # 範囲の日付は、チャートの上に Python で作った文字で示す
            "showDetail": False,
            "showDataShadow": False,
            "brushSelect": False,
            "borderColor": palette.muted,
            "fillerColor": palette.slider,
            "handleStyle": {"color": palette.surface, "borderColor": palette.text},
            "moveHandleStyle": {"color": palette.muted},
        },
    ]


def _titles(view: DashboardView) -> tuple[str, str, str]:
    return (
        f"発電・消費（kWh、{UNIT_LABELS[view.unit]}）",
        "売電 ↑・買電 ↓（kWh）",
        "充電 ↑・放電 ↓（kWh、推計）",
    )


def _arrange(layout: _Layout, series: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """画面の大きさで変わる設定だけを返す。並びの順で、元の設定に上書きされる。

    スマートフォンでは、棒が多いとき、系列ごとに 1 つの図形にまとめて描く。すべての棒を元の高さのまま描くため、
    最大値も最小値も消えない。棒ごとの見た目（一部だけの合計の斜線）は描けない。
    """
    bottom, height = layout.slider
    return {
        "title": [{"top": top} for top in layout.titles],
        "grid": [{"top": top, "height": height} for top, height in layout.grids],
        "xAxis": [{"axisLabel": {"show": has_dates}} for has_dates in layout.dates],
        "dataZoom": [{}, {"bottom": bottom, "height": height}],
        "series": [
            # progressive は、何回かに分けて描き足すまでの棒の数。0 なら、1 回で描く
            {"large": layout is not _WIDE, "largeThreshold": _BATCHED_BARS, "progressive": 0}
            if one["type"] == "bar"
            else {}
            for one in series
        ],
    }


def _title(text: str, top: int | str, palette: Palette) -> dict[str, Any]:
    style = {"color": palette.text, "fontSize": 13, "fontWeight": "bold"}
    return {"text": text, "left": 0, "top": top, "padding": 0, "textStyle": style}


def _label_formatter(view: DashboardView) -> str:
    length = view.period.end - view.period.start
    match view.unit:
        case Unit.HOUR:
            return _TIME_FORMATTER if length <= LONGEST_UNIT[Unit.DAY] else _DATE_TIME_FORMATTER
        case Unit.DAY | Unit.WEEK:
            # 1 年より長ければ、月日だけでは決まらない
            return _DATE_FORMATTER if length <= LONGEST_UNIT[Unit.YEAR] else _FULL_DATE_FORMATTER
        case Unit.MONTH | Unit.YEAR:
            return _AS_IS_FORMATTER


def _period_axis(view: DashboardView, panel: int, palette: Palette) -> dict[str, Any]:
    return {
        "type": "category",
        "gridIndex": panel,
        "data": [format_unit_period(period, view.unit) for period in view.unit_periods],
        "axisTick": {"show": False},
        "axisLine": {"lineStyle": {"color": palette.muted}},
        "axisLabel": {"color": palette.muted, "hideOverlap": True, ":formatter": _label_formatter(view)},
    }


def _energy_axis(panel: int, palette: Palette) -> dict[str, Any]:
    return {
        "type": "value",
        "gridIndex": panel,
        "splitNumber": 5 if panel == 0 else 2,
        "axisLabel": {"color": palette.muted, ":formatter": _ABSOLUTE_FORMATTER},
        "splitLine": {"lineStyle": {"color": palette.grid}},
    }


def _bars(item: EnergyItem, totals: Sequence[EnergyTotal], panel: int, palette: Palette) -> dict[str, Any]:
    is_downward = item in _DOWNWARD
    return {
        "type": "bar",
        "name": ITEM_LABELS[item],
        "xAxisIndex": panel,
        "yAxisIndex": panel,
        "barMaxWidth": 24,
        # 下の 2 つの枠では、上向きと下向きの棒を同じ位置に重ねる。積み上げ（stack）では、
        # 下向きの項目の 0 が上向きの棒の先に積まれ、「0」の文字が離れた位置に出る
        "barGap": "10%" if panel == 0 else "-100%",
        "barCategoryGap": "25%",
        "itemStyle": {"color": palette.items[item], "borderRadius": [0, 0, 2, 2] if is_downward else [2, 2, 0, 0]},
        "labelLayout": {"hideOverlap": True},
        "data": [_bar(total, is_downward=is_downward, palette=palette) for total in totals],
    }


def _bar(total: EnergyTotal, *, is_downward: bool, palette: Palette) -> dict[str, Any]:
    if total.total_wh is None:
        return {"value": None, "text": format_total(total)}

    kwh = to_kwh(total.total_wh)
    bar: dict[str, Any] = {"value": -kwh if is_downward and kwh else kwh, "text": format_total(total, " kWh")}
    if not is_complete(total):
        stripes = {"symbol": "rect", "dashArrayX": [1, 0], "dashArrayY": [2, 3], "rotation": -0.785}
        bar["itemStyle"] = {"decal": stripes | {"color": palette.surface}}

    return bar


def _label_zeros(
    bars: list[dict[str, Any]], totals: Sequence[EnergyTotal], *, is_downward: bool, palette: Palette
) -> None:
    """高さのない棒は、値がない場合と見分けられないため「0」と書く。隠している項目には棒がない。"""
    for bar, total in zip(bars, totals, strict=False):
        if total.total_wh != 0:
            continue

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


def _missing_marks(shown_series: Sequence[Sequence[EnergyTotal]], panel: int, palette: Palette) -> dict[str, Any]:
    """値がない集計単位に付ける、× 印と縦書きの理由。枠の中の一部の項目だけなら、項目名も書く。"""
    marks = []
    for index, totals in enumerate(zip(*shown_series, strict=True)):
        missing = [total for total in totals if total.total_wh is None]
        if missing:
            names = "" if len(missing) == len(totals) else "".join(ITEM_LABELS[total.item][:2] for total in missing)
            # 縦書きで長いと、上の枠の目盛りに重なる。「データ」を除いても、× 印と合わせて意味が分かる
            reason = "\n".join(names + missing_label(missing[0]).removeprefix("データ"))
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


def _average_line(item: EnergyItem, days: int, averages: Sequence[MovingAverage], palette: Palette) -> dict[str, Any]:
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
            else {"value": to_kwh(average.mean_wh), "text": format_average(average, " kWh")}
            for average in averages
        ],
    }
