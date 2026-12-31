"""Streamlit と、非公式の streamlit-echarts による試作。"""

from typing import Any

import streamlit as st
import streamlit_ui
from chart import CHART_CSS, CHART_HEIGHT, VALUE_FORMATTER, View
from streamlit_echarts import JsCode, st_echarts

# datazoom の値をそのまま返すと、イベントのたびに再実行される。操作が止まるまで待ち、独自のイベントに 1 回だけ流す
ON_ZOOM = """(p) => {
  const { start, end } = p.batch ? p.batch[0] : p;
  clearTimeout(chart.pocTimer);
  chart.pocTimer = setTimeout(() => chart.getZr().trigger("range", [start, end]), 250);
}"""
EVENTS = {
    "datazoom": ON_ZOOM,
    # 戻り値が Python に送られ、再実行される。zr: は、ECharts の描画の土台（zrender）のイベントを表す
    "zr:range": "(range) => range",
    # 検証用。何も返さないので Python には送られない
    "finished": "() => { window.pocFinished?.(chart); }",
}


def _render(_view: View, option: dict[str, Any], _version: int) -> list[float] | None:
    # 部品に CSS を渡す引数がないため、streamlit-echarts が内部で使うクラス名に頼る
    st.html("<style>.echarts-container { " + CHART_CSS + " }</style>")
    tooltip = option["tooltip"] | {"valueFormatter": JsCode(VALUE_FORMATTER)}
    # 既定の theme="streamlit" では、明暗が変わるとチャートが作り直され、拡大した範囲が失われる
    result = st_echarts(option | {"tooltip": tooltip}, theme="", events=EVENTS, height=f"{CHART_HEIGHT}px", key="chart")
    return result.chart_event


streamlit_ui.run("Streamlit + streamlit-echarts", _render)
