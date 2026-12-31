"""Streamlit の 2 つの試作で共通の画面。チャートの描画だけを引数で差し替える。"""

from collections.abc import Callable
from typing import Any

import streamlit as st
from chart import (
    AVERAGES,
    PERIODS,
    REDUCTIONS,
    SERIES,
    UNITS,
    View,
    build_option,
    percent_to_range,
    period_range,
    summarize,
)
from synthetic import DATASETS

# チャートを描き、ズーム操作による再実行のときだけ、操作後の範囲（0〜100 の割合の組）を返す
Renderer = Callable[[View, dict[str, Any], int], list[float] | None]


def _query(name: str, choices: list[str], default: str) -> str:
    value = st.query_params.get(name, default)
    return value if value in choices else default


def _controls() -> tuple[View, str]:
    with st.container(horizontal=True):
        period = st.segmented_control(
            "期間",
            list(PERIODS),
            default=_query("period", list(PERIODS), "1か月"),
            required=True,
            label_visibility="collapsed",
        )
        unit = st.segmented_control(
            "集計単位",
            list(UNITS),
            default=_query("unit", list(UNITS), "日"),
            required=True,
            label_visibility="collapsed",
        )

    with st.container(horizontal=True):
        names = list(SERIES.values())
        average = [_query("average", [*AVERAGES, "なし"], "7日平均")]
        shown = st.pills("系列", names, selection_mode="multi", default=names, label_visibility="collapsed")
        averages = st.pills(
            "移動平均",
            list(AVERAGES),
            selection_mode="multi",
            default=[name for name in average if name in AVERAGES],
            label_visibility="collapsed",
        )

    view = View(
        dataset=_query("dataset", list(DATASETS), "h3"),
        unit=UNITS[unit],
        hidden=frozenset(column for column, label in SERIES.items() if label not in shown),
        averages=frozenset(AVERAGES[label] for label in averages),
        # テーマはブラウザの設定に従う。変えられるのは画面右上のメニューだけで、Python からは切り替えられない
        dark=st.context.theme.type == "dark",
        reduction=_query("reduction", list(REDUCTIONS), "none"),
    )
    return view, period


@st.fragment
def _chart(view: View, render: Renderer) -> None:
    """チャートと表示範囲の合計。ズームのたびに、この関数だけが再実行される。"""
    state = st.session_state
    summary = st.empty()
    # 操作部品が変わったときだけ設定を作り直す。ズームによる再実行で設定を変えると、操作中の範囲が巻き戻る
    drawn = (view, state.period)
    if state.get("drawn") != drawn:
        state.drawn = drawn
        state.version = state.get("version", 0) + 1
        state.option = build_option(view, state.visible)

    zoom = render(view, state.option, state.version)
    if zoom is not None:
        state.visible = percent_to_range(view.dataset, *zoom)

    state.runs = state.get("runs", 0) + 1
    summary.markdown(f"表示範囲: {summarize(view.dataset, state.visible)}　（更新 {state.runs} 回）")


def run(title: str, render: Renderer) -> None:
    """画面全体を組み立てる。

    Args:
        title: 画面の題名。
        render: ECharts を描画する関数。
    """
    st.set_page_config(page_title=title, layout="wide")
    st.markdown(f"**{title}**（架空データ）")
    view, period = _controls()
    if st.session_state.get("period") != period:
        st.session_state.period = period
        st.session_state.visible = period_range(view.dataset, period)

    _chart(view, render)
