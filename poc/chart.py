"""3 つの試作で共通の集計と ECharts の設定。フレームワークには依存しない。"""

import math
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

import numpy as np
from synthetic import COLUMNS, Dataset, generate

PERIODS: dict[str, int | None] = {
    "1日": 1,
    "1週": 7,
    "1か月": 30,
    "3か月": 91,
    "6か月": 182,
    "1年": 365,
    "全期間": None,
}
UNITS = {"元データ": "raw", "日": "day", "週": "week", "月": "month", "年": "year"}
SERIES = {
    "generation": "発電",
    "consumption": "消費",
    "sell": "売電",
    "buy": "買電",
    "charge": "充電（推計）",
    "discharge": "放電（推計）",
}
AVERAGES = {"7日平均": 7, "30日平均": 30, "90日平均": 90}
# ECharts 側の描画の軽減。none は無し、lttb は全系列の間引き（sampling）、large は棒を大量データ用の描画にして線を間引く
REDUCTIONS = ("none", "lttb", "large")

CHART_HEIGHT = 560
# 縦の指の動きだけをページのスクロールに渡し、横の動きとピンチはチャートが受け取る
CHART_CSS = "touch-action: pan-y"
# ツールチップの値の書式。文字列のテンプレートでは欠損を区別できないため、JavaScript の関数にする
VALUE_FORMATTER = "(v) => (v == null ? '欠損' : Math.abs(v).toFixed(2) + ' kWh')"
_DAY_MS = 24 * 60 * 60 * 1000
# 移動平均の窓に、これより多く欠損があれば算出しない
_MAX_MISSING_RATIO = 0.1

_COLORS = {
    False: {
        "generation": "#d98200",
        "consumption": "#2563c9",
        "sell": "#2e8b57",
        "buy": "#c0392b",
        "charge": "#7b52ab",
        "discharge": "#a0689f",
        "text": "#333333",
        "line": "#d5d8dc",
        "panel": "#ffffff",
    },
    True: {
        "generation": "#f5b041",
        "consumption": "#6ea8fe",
        "sell": "#58c98b",
        "buy": "#f1776a",
        "charge": "#b794f4",
        "discharge": "#d9a5d8",
        "text": "#e5e7eb",
        "line": "#3f4652",
        "panel": "#1f242d",
    },
}


@dataclass(frozen=True)
class View:
    """ズーム範囲以外の、画面の操作で決まる表示状態。"""

    dataset: str = "h3"
    unit: str = "day"
    hidden: frozenset[str] = frozenset()
    averages: frozenset[int] = frozenset({7})
    dark: bool = False
    reduction: str = "none"


def _to_ms(times: np.ndarray) -> np.ndarray:
    # 日本時間の壁時計を UTC とみなしたミリ秒。useUTC と組み合わせ、端末のタイムゾーンに関係なく日本時間で表示する
    return times.astype("datetime64[ms]").astype(np.int64)


def _bucket_starts(times: np.ndarray, unit: str) -> np.ndarray:
    """各区間が属する日・週・月・年の始まりを返す。週は月曜始まり。"""
    if unit == "raw":
        return times

    if unit == "week":
        days = times.astype("datetime64[D]").astype(np.int64)
        return ((days + 3) // 7 * 7 - 3).astype("datetime64[D]")

    code = {"day": "D", "month": "M", "year": "Y"}[unit]
    return times.astype(f"datetime64[{code}]")


def _sum_by(values: np.ndarray, first: np.ndarray) -> np.ndarray:
    """まとまりごとの合計。一部が欠損なら残りの合計、すべて欠損なら NaN にする。"""
    valid = ~np.isnan(values)
    total = np.add.reduceat(np.where(valid, values, 0.0), first)
    return np.where(np.add.reduceat(valid.astype(np.int64), first) > 0, total, np.nan)


def _moving_average(data: Dataset, column: str, days: int, last: np.ndarray, sizes: np.ndarray) -> np.ndarray:
    """直近 N 日の平均を、集計単位の長さに合わせた電力量で返す。

    元の区間から計算するため、集計単位を変えても平均する期間は変わらない。
    """
    window = days * data.samples_per_day
    values = data.values[column]
    valid = ~np.isnan(values)
    total = np.concatenate([[0.0], np.cumsum(np.where(valid, values, 0.0))])
    count = np.concatenate([[0], np.cumsum(valid)])
    begin = last + 1 - window
    enough = begin >= 0
    begin = np.maximum(begin, 0)
    samples = count[last + 1] - count[begin]
    enough &= samples >= window * (1 - _MAX_MISSING_RATIO)
    mean = (total[last + 1] - total[begin]) / np.maximum(samples, 1)
    return np.where(enough, mean * sizes, np.nan)


def _to_list(values: np.ndarray) -> list[float | None]:
    # NaN は JSON で表せないため、欠損は null にする。0.0 を足すのは、符号を反転した 0 が -0.0 になるのを防ぐため
    return [None if math.isnan(value) else value for value in (np.round(values, 2) + 0.0).tolist()]


@lru_cache(maxsize=4)
def build_source(dataset: str, unit: str) -> dict[str, list[Any]]:
    """ECharts の dataset に渡す、項目ごとの値の一覧を作る。

    買電と放電は、下向きに積み上げるため負にする。
    """
    data = generate(dataset)
    starts = _bucket_starts(data.times, unit)
    first = np.flatnonzero(np.concatenate([[True], starts[1:] != starts[:-1]]))
    sizes = np.diff(np.append(first, starts.size))
    source: dict[str, list[Any]] = {"time": _to_ms(starts[first]).tolist()}
    for column in COLUMNS:
        sign = -1 if column in {"buy", "discharge"} else 1
        source[column] = _to_list(sign * _sum_by(data.values[column], first))

    last = first + sizes - 1
    for days in AVERAGES.values():
        for column in ("generation", "consumption"):
            source[f"{column}_ma{days}"] = _to_list(_moving_average(data, column, days, last, sizes))

    return source


def bounds(dataset: str) -> tuple[int, int]:
    """データの始まりと終わりの時刻（ミリ秒）。横軸の範囲を集計単位によらず一定にする。"""
    data = generate(dataset)
    start, last = _to_ms(data.times[[0, -1]]).tolist()
    return start, last + data.step_minutes * 60 * 1000


def period_range(dataset: str, period: str) -> tuple[int, int]:
    """期間の選択肢に対応する、直近の表示範囲（ミリ秒）を返す。"""
    start, end = bounds(dataset)
    days = PERIODS[period]
    return (start if days is None else max(start, end - days * _DAY_MS)), end


def percent_to_range(dataset: str, start: float, end: float) -> tuple[int, int]:
    """ECharts の datazoom イベントの割合（0〜100）を、時刻の範囲（ミリ秒）に直す。"""
    low, high = bounds(dataset)
    return round(low + (high - low) * start / 100), round(low + (high - low) * end / 100)


def _total(values: np.ndarray) -> str:
    # np.nansum は、すべて欠損でも 0 を返す
    return "算出不能" if np.isnan(values).all() else f"{np.nansum(values):,.1f} kWh"


def summarize(dataset: str, visible: tuple[int, int]) -> str:
    """表示範囲の合計を文字列にする。欠損があればその区間の数を示し、有効な値がない項目は算出不能とする。"""
    data = generate(dataset)
    times = _to_ms(data.times)
    low, high = np.searchsorted(times, visible)
    begin, end = (np.datetime64(value, "ms").astype("datetime64[m]").item() for value in visible)
    totals = " / ".join(
        f"{SERIES[column]} {_total(data.values[column][low:high])}"
        for column in ("generation", "consumption", "sell", "buy")
    )
    missing = int(np.isnan(data.values["generation"][low:high]).sum())
    note = f"（欠損 {missing} 区間を除く）" if missing else ""
    return f"{begin:%Y/%m/%d %H:%M} 〜 {end:%Y/%m/%d %H:%M}　{totals}{note}"


def _series(view: View, colors: dict[str, str]) -> list[dict[str, Any]]:
    def base(column: str, name: str, panel: int) -> dict[str, Any]:
        return {
            "id": column,
            "name": name,
            "xAxisIndex": panel,
            "yAxisIndex": panel,
            "encode": {"x": "time", "y": column},
        }

    sampling = {"sampling": "lttb"}
    bar = {"type": "bar", "large": view.reduction == "large", "barMaxWidth": 40}
    bar |= sampling if view.reduction == "lttb" else {}
    line = {"type": "line", "showSymbol": False, "connectNulls": False}
    line |= sampling if view.reduction != "none" else {}
    series = [
        base("generation", SERIES["generation"], 0) | bar | {"itemStyle": {"color": colors["generation"]}},
        base("consumption", SERIES["consumption"], 0)
        | line
        | {"lineStyle": {"color": colors["consumption"], "width": 1.5}, "itemStyle": {"color": colors["consumption"]}},
    ]
    series += [
        base(column, SERIES[column], 1) | bar | {"stack": "flow", "itemStyle": {"color": colors[column]}}
        for column in ("sell", "charge", "buy", "discharge")
    ]
    # NiceGUI の ui.echart は、系列の数が同じなら前回の設定に上書きする。前の系列が残らないよう、構成を一定にする
    for days in AVERAGES.values():
        for column in ("generation", "consumption"):
            style = {"color": colors[column], "width": 2, "type": {7: "dotted", 30: "dashed", 90: "solid"}[days]}
            average = base(f"{column}_ma{days}", f"{SERIES[column]} {days}日平均", 0) | line
            average |= {"lineStyle": style, "itemStyle": {"color": colors[column]}, "z": 5}
            series.append(average)

    return series


def build_option(view: View, visible: tuple[int, int]) -> dict[str, Any]:
    """ECharts の設定を作る。JavaScript の関数は含めない。

    Args:
        view: 表示状態。
        visible: 表示範囲（ミリ秒）。
    """
    colors = _COLORS[view.dark]
    source = dict(build_source(view.dataset, view.unit))
    for days in set(AVERAGES.values()) - view.averages:
        # 前回の値がブラウザに残らないよう、項目を省かずに空で上書きする
        source |= {f"{column}_ma{days}": [] for column in ("generation", "consumption")}

    selected = {label: column not in view.hidden for column, label in SERIES.items()}
    for days in AVERAGES.values():
        for column in ("generation", "consumption"):
            selected[f"{SERIES[column]} {days}日平均"] = days in view.averages and column not in view.hidden

    low, high = bounds(view.dataset)
    zoom: dict[str, Any] = {
        "xAxisIndex": [0, 1],
        # 範囲外の値を除いて縦軸を計算させ、表示範囲に合わせて縦軸を自動調整する
        "filterMode": "filter",
        "minValueSpan": _DAY_MS // 4,
        "startValue": visible[0],
        "endValue": visible[1],
    }
    # 既定では、チャートの上から始めた縦スワイプをすべて止め、ページをスクロールできなくなる
    inside = {"id": "inside", "type": "inside", "preventDefaultMouseMove": False}

    axis = {
        "type": "time",
        "min": low,
        "max": high,
        "axisLine": {"lineStyle": {"color": colors["line"]}},
        "axisLabel": {"color": colors["text"], "hideOverlap": True},
        "splitLine": {"show": False},
    }
    value_axis = {
        "type": "value",
        "name": "kWh",
        "nameTextStyle": {"color": colors["text"]},
        "axisLabel": {"color": colors["text"]},
        "splitLine": {"lineStyle": {"color": colors["line"]}},
    }
    return {
        "useUTC": True,
        "animation": False,
        "backgroundColor": "transparent",
        "dataset": {"id": "main", "source": source},
        "legend": {
            "type": "scroll",
            "top": 0,
            "selectedMode": False,
            "data": [name for name, shown in selected.items() if shown],
            "selected": selected,
            "textStyle": {"color": colors["text"]},
        },
        "tooltip": {
            "trigger": "axis",
            "confine": True,
            "axisPointer": {"type": "cross"},
            "backgroundColor": colors["panel"],
            "borderColor": colors["line"],
            "textStyle": {"color": colors["text"], "fontSize": 12},
        },
        "axisPointer": {"link": [{"xAxisIndex": "all"}]},
        "grid": [
            {"left": 48, "right": 12, "top": 48, "height": 250},
            {"left": 48, "right": 12, "top": 340, "height": 130},
        ],
        "xAxis": [axis | {"gridIndex": 0}, axis | {"gridIndex": 1}],
        "yAxis": [value_axis | {"gridIndex": 0}, value_axis | {"gridIndex": 1}],
        "dataZoom": [
            inside | zoom,
            {"id": "slider", "type": "slider", "bottom": 8, "height": 32, **zoom},
        ],
        "series": _series(view, colors),
    }


def build_theme(view: View) -> dict[str, dict[str, Any]]:
    """明暗それぞれの配色だけを変えるための、データとズーム範囲を除いた設定を作る。"""
    styles = {}
    for name, dark in (("light", False), ("dark", True)):
        option = build_option(replace(view, dark=dark), (0, 0))
        styles[name] = {key: value for key, value in option.items() if key not in ("dataset", "dataZoom")}

    return styles
