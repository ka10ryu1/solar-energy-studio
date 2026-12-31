"""NiceGUI の画面。表示する内容は summary・chart・table が作り、ここでは部品の配置と操作だけを扱う。"""

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from typing import Any

from nicegui import ui

from solar_energy_studio.analytics.metrics import available_windows
from solar_energy_studio.analytics.periods import Unit
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.chart import CHART_HEIGHT, build_chart
from solar_energy_studio.gui.palette import LINE_STYLES, build_css_variables, css_variable
from solar_energy_studio.gui.selection import Shown
from solar_energy_studio.gui.summary import Figure, build_summary
from solar_energy_studio.gui.table import PERIOD_COLUMN, build_table
from solar_energy_studio.gui.text import BASE_LABELS, ITEM_LABELS, SPAN_LABELS, average_label
from solar_energy_studio.gui.view import DEFAULT_BASE, DEFAULT_SPAN, ITEMS, DashboardView, build_view
from solar_energy_studio.loading import describe_failure

# 最初に表示する移動平均。週ごとの 7 日平均は、すべて揃った週では棒と同じ値になるため、最初は表示しない
_DEFAULT_WINDOWS = {Unit.DAY: frozenset({7, 30}), Unit.WEEK: frozenset({30, 90})}
_CHART_MODE, _TABLE_MODE = "グラフ", "数値一覧"
_TOGGLE_PROPS = "dense no-caps unelevated padding='4px 10px' toggle-color=grey-8"

_CSS = """
body { background: var(--ses-surface); color: var(--ses-text); }
.nicegui-content { padding: 8px 12px; gap: 8px; max-width: 1400px; margin: 0 auto; }
.ses-muted { color: var(--ses-muted); }
.ses-badge { border: 2px solid currentColor; border-radius: 4px; padding: 0 8px; font-weight: 700; }
.ses-swatch { width: 12px; height: 12px; border-radius: 2px; }
.ses-hatch { background: repeating-linear-gradient(-45deg, var(--ses-muted) 0 2px, var(--ses-surface) 2px 4px); }
.ses-line { width: 22px; border-top: 2px solid var(--ses-text); }
.ses-table { background: var(--ses-surface); }
.ses-table th:first-child, .ses-table td:first-child {
  position: sticky; left: 0; z-index: 1; background: var(--ses-surface); }
.ses-table td { font-variant-numeric: tabular-nums; }
"""


def create_root(loaded: Future[EnergyData]) -> Callable[[], Awaitable[None]]:
    """ブラウザが開くたびに画面を作る関数を返す。データの準備が終わっていなければ、終わるまで処理中と表示する。"""

    async def root() -> None:
        ui.add_css(build_css_variables() + _CSS)
        ui.on_exception(_notify_error)
        with ui.row().classes("w-full items-center gap-x-4 gap-y-1") as header:
            ui.label("架空データを表示中").classes("ses-badge")
            ui.label("Solar Energy Studio").classes("text-lg font-bold max-sm:hidden")

        if not loaded.done():
            with ui.row().classes("items-center") as progress:
                ui.spinner(size="md")
                ui.label("データを準備しています…")

            client = ui.context.client
            await client.connected()
            # wait は、待つのをやめても読み込みを取り消さない。ほかの画面も同じ読み込みを待っている
            waiting = asyncio.wrap_future(loaded)
            # 失敗を取り出さずに捨てると、asyncio が例外の本文と traceback をログに出す。
            # 待つ途中で画面が閉じた場合にも取り出すよう、コールバックで行う
            waiting.add_done_callback(asyncio.Future.exception)
            await asyncio.wait([waiting])
            if client.is_deleted:
                # 閉じた画面や、接続しない要求（curl など）の画面は、待つ間に片付けられ、もう部品に触れられない
                return

            progress.delete()

        error = loaded.exception()
        if error is not None:
            # サーバーを止める処理（__main__.py）と並んで進むため、表示が間に合わないこともある。
            # ログと端末への表示は、そちらで必ず行う
            ui.label(f"データを準備できませんでした。{describe_failure(error)}。")
            ui.label("アプリを終了します。原因を取り除いてから、起動し直してください。")
            return

        data = loaded.result()
        view = build_view(data, DEFAULT_SPAN, DEFAULT_BASE)
        if view is None:
            ui.label("表示できるデータがありません。")
            return

        _Dashboard(data, view, header)

    return root


class _Dashboard:
    """1 つのブラウザ画面の状態と部品。集計元のデータは、開いているすべての画面で共有する。"""

    def __init__(self, data: EnergyData, view: DashboardView, header: ui.row) -> None:
        self._data = data
        self._view = view
        self._windows_by_unit = dict(_DEFAULT_WINDOWS)
        self._dark = ui.dark_mode(False)
        with header:
            ui.space()
            ui.switch("ダーク", on_change=self._redraw).props("dense").bind_value_to(self._dark, "value")

        with ui.row().classes("items-center gap-x-6 gap-y-1"):
            self._span = ui.toggle(SPAN_LABELS, value=DEFAULT_SPAN, on_change=self._change_period)
            self._span.props(_TOGGLE_PROPS)
            with ui.row().classes("items-center gap-2"):
                ui.label("比較").classes("text-sm ses-muted")
                self._base = ui.toggle(self._base_options(), value=view.base, on_change=self._change_period)
                self._base.props(_TOGGLE_PROPS)

        self._summary = ui.column().classes("w-full gap-1")
        with ui.row().classes("items-center gap-x-6 gap-y-1"):
            mode = ui.toggle([_CHART_MODE, _TABLE_MODE], value=_CHART_MODE).props(_TOGGLE_PROPS)
            with ui.row().classes("items-center gap-x-4 gap-y-1 text-sm") as marks:
                _build_mark_legend()

            marks.bind_visibility_from(mode, "value", value=_CHART_MODE)

        with ui.row().classes("items-center gap-x-4 gap-y-1"):
            self._items = {
                item: self._choice(ITEM_LABELS[item], "ses-swatch", f"background: var({css_variable(item)})")
                for item in ITEMS
            }
            self._windows = {
                days: self._choice(
                    average_label(days),
                    "ses-line",
                    f"border-top-style: {LINE_STYLES[days]}",
                    days in _DEFAULT_WINDOWS[view.unit],
                )
                for days in available_windows(view.unit)
            }

        # 縦の指の動きは、チャートで止めずにページのスクロールへ渡す
        self._chart = ui.echart(self._chart_options()).style(f"height: {CHART_HEIGHT}px; touch-action: pan-y")
        self._chart.classes("w-full").bind_visibility_from(mode, "value", value=_CHART_MODE)
        with ui.column().classes("w-full gap-1").bind_visibility_from(mode, "value", value=_TABLE_MODE):
            ui.label(
                "単位は kWh。（ ）は、データがある時間／全体の時間。平均の（ ）は、平均した期間のうちデータがある割合"
            ).classes("text-sm ses-muted")
            self._table = ui.table(rows=[], row_key=PERIOD_COLUMN).classes("w-full ses-table")
            self._table.props("dense flat bordered")

        self._redraw()

    def _choice(self, label: str, sample_class: str, sample_style: str, value: bool = True) -> ui.checkbox:
        """表示する項目のチェックボックスを、凡例を兼ねた色や線の見本と一緒に作る。"""
        with ui.row().classes("items-center gap-1"):
            box = ui.checkbox(label, value=value, on_change=self._redraw).props("dense color=grey-8")
            ui.element("div").classes(sample_class).style(sample_style)

        return box

    def _shown(self) -> Shown:
        return Shown(
            frozenset(item for item, box in self._items.items() if box.value),
            frozenset(days for days, box in self._windows.items() if box.value),
        )

    def _base_options(self) -> dict[Any, str]:
        return {base: BASE_LABELS[base] for base in self._view.bases}

    def _chart_options(self) -> dict[str, Any]:
        return build_chart(self._view, self._shown(), dark=bool(self._dark.value))

    def _change_period(self) -> None:
        view = build_view(self._data, self._span.value, self._base.value)
        if view is None or view == self._view:
            return

        before, self._view = self._view, view
        if view.unit is not before.unit:
            # 移動平均の選択は、集計単位ごとに覚えておく
            self._windows_by_unit[before.unit] = self._shown().windows
            for days, box in self._windows.items():
                box.value = days in self._windows_by_unit[view.unit]

        # 選べる比較対象が減ると選択も変わり、この処理がもう一度呼ばれるが、上の比較で終わる
        self._base.set_options(self._base_options(), value=view.base)
        self._redraw()

    def _redraw(self) -> None:
        self._summary.clear()
        with self._summary:
            _build_summary(self._view)

        self._chart.options.clear()
        self._chart.options.update(self._chart_options())
        self._chart.update()
        self._table.columns, self._table.rows = build_table(self._view, self._shown())


def _build_mark_legend() -> None:
    with ui.row().classes("items-center gap-1"):
        ui.element("div").classes("ses-swatch ses-hatch")
        ui.label("一部だけの合計")

    ui.label("× 値なし（欠損・算出不能）")
    ui.label("0 ゼロ")


def _build_summary(view: DashboardView) -> None:
    summary = build_summary(view)
    with ui.row().classes("w-full items-start gap-x-8 gap-y-2"):
        with ui.column().classes("gap-0"):
            ui.label(f"{summary.generation.label}　{summary.period}").classes("text-sm ses-muted")
            ui.label(summary.generation.value).classes("text-4xl font-bold").mark("generation")
            _build_note(summary.generation)

        with ui.column().classes("gap-0"):
            ui.label(summary.comparison.change).classes("text-xl font-bold").mark("change")
            if summary.comparison.reason is not None:
                ui.label(summary.comparison.reason).classes("text-sm")

            ui.label(summary.comparison.base).classes("text-sm ses-muted")
            for note in summary.comparison.notes:
                ui.label(note).classes("text-sm")

    with ui.element("div").classes("grid grid-cols-3 gap-x-3 sm:gap-x-8"):
        for figure in summary.others:
            with ui.column().classes("gap-0"):
                ui.label(figure.label).classes("text-sm ses-muted")
                ui.label(figure.value).classes("text-lg font-bold")
                _build_note(figure)


def _build_note(figure: Figure) -> None:
    if figure.note is not None:
        ui.label(figure.note).classes("text-xs ses-muted break-keep")


def _notify_error() -> None:
    # ログへの記録は、NiceGUI が行う
    ui.notify("処理に失敗しました。画面を読み込み直してください。", type="negative")
