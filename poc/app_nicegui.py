"""NiceGUI と、標準の ui.echart による試作。"""

import argparse
from dataclasses import replace
from typing import Any

from chart import (
    AVERAGES,
    CHART_CSS,
    CHART_HEIGHT,
    PERIODS,
    REDUCTIONS,
    SERIES,
    UNITS,
    VALUE_FORMATTER,
    View,
    build_option,
    percent_to_range,
    period_range,
    summarize,
)
from nicegui import ui
from nicegui.events import GenericEventArguments, ValueChangeEventArguments
from synthetic import DATASETS

# NiceGUI の既定の 3 秒では、スマートフォンで別のアプリに切り替えたときや、重い描画で画面が数秒止まったときに、
# ページが読み込み直されて表示範囲を失う
RECONNECT_TIMEOUT = 600.0


class Dashboard:
    """1 つのブラウザ画面の状態と部品。"""

    def __init__(self, view: View, period: str) -> None:
        self.view = view
        self.visible = period_range(view.dataset, period)
        self.runs = 0
        self.dark = ui.dark_mode(view.dark)
        ui.label("NiceGUI + ui.echart（架空データ）").classes("font-bold")
        with ui.row().classes("items-center gap-2"):
            ui.toggle(list(PERIODS), value=period, on_change=self._on_period).props("dense no-caps padding='4px 8px'")
            units = {value: label for label, value in UNITS.items()}
            ui.toggle(units, value=view.unit, on_change=self._on_unit).props("dense no-caps padding='4px 8px'")
            ui.switch("ダーク", value=view.dark, on_change=self._on_dark)

        with ui.row().classes("items-center gap-2"):
            self.series = {
                column: ui.checkbox(label, value=True, on_change=self._on_items).props("dense")
                for column, label in SERIES.items()
            }
            self.averages = {
                days: ui.checkbox(label, value=days in view.averages, on_change=self._on_items).props("dense")
                for label, days in AVERAGES.items()
            }

        self.summary = ui.label().classes("text-sm")
        self.chart = ui.echart(self._option()).classes("w-full").style(f"height: {CHART_HEIGHT}px; {CHART_CSS}")
        # 操作中は間引き、最後の範囲は必ず受け取る
        self.chart.on("chart:datazoom", self._on_zoom, ["batch", "start", "end"], throttle=0.25, leading_events=False)
        # 検証用。Python には送られない
        self.chart.on("chart:finished", js_handler=f"() => window.pocFinished?.(getElement({self.chart.id}).chart)")
        self._update_summary()

    def _option(self) -> dict[str, Any]:
        option = build_option(self.view, self.visible)
        option["tooltip"][":valueFormatter"] = VALUE_FORMATTER
        return option

    def _update_summary(self) -> None:
        self.runs += 1
        self.summary.text = f"表示範囲: {summarize(self.view.dataset, self.visible)}　（更新 {self.runs} 回）"

    def _redraw(self) -> None:
        self.chart.options.clear()
        self.chart.options.update(self._option())
        self.chart.update()
        self._update_summary()

    def _on_period(self, event: ValueChangeEventArguments[Any]) -> None:
        self.visible = period_range(self.view.dataset, event.value)
        self._redraw()

    def _on_unit(self, event: ValueChangeEventArguments[Any]) -> None:
        self.view = replace(self.view, unit=event.value)
        self._redraw()

    def _on_dark(self, event: ValueChangeEventArguments[Any]) -> None:
        self.dark.value = event.value
        self.view = replace(self.view, dark=event.value)
        self._redraw()

    def _on_items(self) -> None:
        hidden = frozenset(column for column, box in self.series.items() if not box.value)
        averages = frozenset(days for days, box in self.averages.items() if box.value)
        self.view = replace(self.view, hidden=hidden, averages=averages)
        self._redraw()

    def _on_zoom(self, event: GenericEventArguments) -> None:
        zoom = event.args["batch"][0] if event.args.get("batch") else event.args
        self.visible = percent_to_range(self.view.dataset, zoom["start"], zoom["end"])
        self._update_summary()


@ui.page("/")
def page(
    dataset: str = "h3", unit: str = "日", period: str = "1か月", average: str = "7日平均", reduction: str = "none"
) -> None:
    """トップページ。不明な値は既定値として扱う。"""
    view = View(
        dataset=dataset if dataset in DATASETS else "h3",
        unit=UNITS.get(unit, "day"),
        averages=frozenset({AVERAGES[average]} if average in AVERAGES else ()),
        reduction=reduction if reduction in REDUCTIONS else "none",
    )
    Dashboard(view, period if period in PERIODS else "1か月")


def main() -> None:
    """サーバーを起動する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="待ち受けるアドレス")
    parser.add_argument("--port", type=int, default=8502, help="待ち受けるポート")
    parser.add_argument(
        "--reconnect-timeout", type=float, default=RECONNECT_TIMEOUT, help="切断後に画面の状態を保つ秒数"
    )
    args = parser.parse_args()
    ui.run(
        host=args.host,
        port=args.port,
        title="NiceGUI + ui.echart",
        reload=False,
        show=False,
        reconnect_timeout=args.reconnect_timeout,
    )


main()
