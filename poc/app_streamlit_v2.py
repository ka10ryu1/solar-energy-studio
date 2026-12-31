"""Streamlit と、Components v2 で自作した部品による試作。"""

from pathlib import Path
from typing import Any

import streamlit as st
import streamlit_ui
from chart import CHART_CSS, CHART_HEIGHT, View, build_theme

chart_component = st.components.v2.component(
    "poc_chart",
    html='<div class="chart"></div>',
    css=".chart { height: " + str(CHART_HEIGHT) + "px; " + CHART_CSS + " }",
    js=(Path(__file__).parent / "chart_component.js").read_text(encoding="utf-8"),
)


def _render(view: View, option: dict[str, Any], version: int) -> list[float] | None:
    data = {
        "option": option,
        "version": version,
        "theme": "dark" if view.dark else "light",
        "styles": build_theme(view),
    }
    return chart_component(key="chart", data=data, on_range_change=lambda: None).range


streamlit_ui.run("Streamlit + Components v2", _render)
