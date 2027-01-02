"""データを表示する画面の部品と操作。表示する内容は、ほかのモジュールで作る。"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from nicegui import ui
from nicegui.events import GenericEventArguments, ValueChangeEventArguments

from solar_energy_studio.analytics.metrics import available_windows
from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span, Unit
from solar_energy_studio.config import FIRST_DATE, LAST_DATE
from solar_energy_studio.gui.chart import (
    CHART_HEIGHT,
    HIDE_TIP_ACTIONS,
    build_chart,
    build_zoom_handler,
    count_tip_lines,
    set_visible_bars,
)
from solar_energy_studio.gui.controls import Choices, Fold
from solar_energy_studio.gui.palette import LINE_STYLES, css_variable
from solar_energy_studio.gui.scope import MAX_LABELED_BARS, Scope, count_bars, resolve_scope
from solar_energy_studio.gui.selection import ITEMS, Shown
from solar_energy_studio.gui.settings import Settings, days_of, parse_custom_period
from solar_energy_studio.gui.summary import Figure, build_summary, build_visible_range
from solar_energy_studio.gui.table import PERIOD_COLUMN, TABLE_SLOTS, build_table
from solar_energy_studio.gui.text import (
    BASE_LABELS,
    ITEM_LABELS,
    SPAN_LABELS,
    UNIT_NAMES,
    average_label,
    describe_missing_windows,
    describe_unit_problems,
    format_length,
    format_period,
)
from solar_energy_studio.gui.view import DashboardView, build_view, total_items
from solar_energy_studio.gui.zoom import bars_from_percent, bars_from_period, parse_zoom, period_of_bars
from solar_energy_studio.models import SOURCE_LABELS, Item
from solar_energy_studio.store import LoadedSource

# 拡大の操作中は、この間隔ごとに、最初と最後の通知だけを受け取って、表示中の範囲の合計を更新する
_ZOOM_INTERVAL_SECONDS = 0.2
# 集計がこれより長くかかるときだけ、処理中と表示する。短い処理のたびに点滅させない
_PROGRESS_DELAY_SECONDS = 0.2
_ROWS_PER_PAGE = 100


@dataclass(frozen=True, slots=True)
class _Request:
    """グラフか数値一覧の内容を決めるもの。これが変わったときだけ描き直す。"""

    source: LoadedSource
    scope: Scope
    shown: Shown
    is_dark: bool
    is_table: bool
    epoch: int
    labels_zeros: bool
    # グラフの範囲はブラウザが持つため、数値一覧のときだけ含める
    table_zoom: Period | None


@dataclass(frozen=True, slots=True)
class _Drawing:
    """描く内容。グラフの設定と数値一覧は、表示するほうだけを作る。"""

    view: DashboardView
    chart: dict[str, Any] | None
    table: tuple[list[dict[str, Any]], list[dict[str, str]]] | None


class Dashboard:
    """1 つのブラウザ画面の状態と部品。集計元のデータは、開いているすべての画面で共有する。"""

    def __init__(
        self,
        source: LoadedSource,
        settings: Settings,
        menu: ui.element,
        badge: ui.label,
        on_settings_change: Callable[[Settings], None],
    ) -> None:
        """部品を並べる。集計結果は `draw` で表示する。

        Args:
            source: 最初に表示する計測元。
            settings: 最初の表示設定。
            menu: 明暗の切り替えを加える、画面の一番上のメニュー。
            badge: どの計測元を表示中かを書く部品。
            on_settings_change: 表示設定が変わるたびに呼ばれる関数。
        """
        self._source = source
        self._badge = badge
        self._settings = settings
        self._on_settings_change = on_settings_change
        self._client = ui.context.client
        self._steps_back = 0
        self._scope = resolve_scope(source.period, settings)

        # 利用者が拡大した範囲。集計単位の長さで広げる前の範囲を覚え、単位を戻したときに元の範囲に戻す
        self._zoom: Period | None = None
        # 横軸か表示範囲を Python から変えるたびに増やす番号
        self._epoch = 0
        # 表示範囲をグラフへ送った epoch。同じ epoch の間は、範囲を送り直さない。
        # 送り直すと、ブラウザで拡大した通知がまだ届いていないときに、その拡大を巻き戻す
        self._sent_epoch: int | None = None

        self._view: DashboardView | None = None
        self._drawn: _Request | None = None
        self._is_drawing = False

        self._build_dark_switch(menu)
        self._build_period_controls()
        self._summary = ui.column().classes("w-full gap-1 ses-flat")
        self._build_display_controls()
        self._build_visible_range()
        # 部品そのものの表示・非表示を切り替えると、古い設定がブラウザへ送り直されるため、外側の要素で切り替える
        self._chart_area = ui.element("div").classes("w-full ses-at-chart")
        self._chart: ui.echart | None = None
        self._build_table()
        self._show_controls()

    @property
    def source(self) -> LoadedSource:
        """選んだ計測元。"""
        return self._source

    @property
    def scope(self) -> Scope:
        """選んだ期間と集計単位。"""
        return self._scope

    async def change_source(self, source: LoadedSource) -> None:
        """計測元か、そのデータを替え、同じ設定で最新の期間を表示する。"""
        self._source = source
        # 前のデータの集計結果を使い回さない
        self._view = None
        self._steps_back = 0
        await self._show_whole()

    async def draw(self) -> None:
        """今の選択に合わせて、集計結果を表示する。

        集計は別のスレッドで行い、待つ間もほかの操作を受け付ける。待つ間に選択が変われば、
        古い結果は捨てて、最新の選択で作り直す。
        """
        if self._is_drawing:
            # 実行中の draw が、最新の選択になるまで繰り返す
            return

        self._is_drawing = True
        try:
            while self._drawn != (request := self._request()):
                drawing = await self._compute(request)
                if self._client.is_deleted:
                    # 待つ間に閉じた画面の部品には、もう触れられない
                    return

                if request == self._request():
                    # 集計を待つ間は前の計測元の値が残るため、値と一緒に書き換える
                    self._badge.set_text(f"{SOURCE_LABELS[request.source.kind]}を表示中")
                    self._badge.set_visibility(True)
                    self._show(request, drawing)
                    self._drawn = request
        finally:
            self._is_drawing = False

    def _request(self) -> _Request:
        settings, unit = self._settings, self._scope.unit
        return _Request(
            self._source,
            self._scope,
            Shown(settings.items, settings.windows[unit]),
            settings.is_dark,
            settings.is_table,
            self._epoch,
            count_bars(self._zoom or self._scope.period, unit) <= MAX_LABELED_BARS,
            self._zoom if settings.is_table else None,
        )

    async def _compute(self, request: _Request) -> _Drawing:
        computing = asyncio.ensure_future(asyncio.to_thread(_build_drawing, self._view, request))
        await asyncio.wait([computing], timeout=_PROGRESS_DELAY_SECONDS)
        if not computing.done() and not self._client.is_deleted:
            self._progress.set_visibility(True)

        try:
            return await computing
        finally:
            if not self._client.is_deleted:
                self._progress.set_visibility(False)

    # 部品の配置

    def _build_dark_switch(self, menu: ui.element) -> None:
        self._dark = ui.dark_mode(self._settings.is_dark)
        with menu:
            ui.space()
            ui.switch("ダーク", value=self._settings.is_dark, on_change=self._change_dark).props("dense")

    def _build_period_controls(self) -> None:
        self._spans = Choices(SPAN_LABELS, self._select_span)
        self._spans.classes("ses-spans")
        with ui.row().classes("items-center gap-2 ses-at-custom") as self._custom:
            limits = f"type=date dense outlined stack-label min={FIRST_DATE} max={LAST_DATE}"
            self._first, self._last = (
                ui.input(label).props(limits).classes("ses-date").on("keydown.enter", self._apply_custom)
                for label in ("開始日", "終了日")
            )
            ui.button("表示", color=None, on_click=self._apply_custom).props("dense outline").classes("ses-button")

        self._custom_error = ui.label().classes("text-sm font-bold ses-at-error").props("role=alert")
        self._custom_error.set_visibility(False)
        self._custom_period: Period | None = None

        with ui.row().classes("items-center gap-x-6 gap-y-1 ses-flat"):
            with ui.row().classes("items-center gap-1 no-wrap ses-at-period"):
                self._back = self._build_move_button("chevron_left", "前の期間", 1)
                self._period = ui.label().classes("font-bold text-center").mark("period")
                self._forward = self._build_move_button("chevron_right", "次の期間", -1)

            with ui.row().classes("items-center gap-2 ses-at-base") as self._base_row:
                ui.label("比較").classes("text-sm ses-muted")
                self._bases = Choices(BASE_LABELS, self._select_base)

    def _build_move_button(self, icon: str, label: str, steps_back: int) -> ui.button:
        button = ui.button(icon=icon, color=None, on_click=lambda: self._move(steps_back))
        return button.props(f'dense outline aria-label="{label}"').classes("ses-button").mark(label)

    def _build_display_controls(self) -> None:
        with ui.row().classes("items-center gap-x-6 gap-y-1 ses-flat"):
            self._modes = Choices({False: "グラフ", True: "数値一覧"}, self._select_mode)
            self._modes.classes("ses-at-mode")
            fold = Fold("表示の設定")
            fold.classes("ses-at-settings")
            with ui.row().classes("items-center gap-2 ses-at-settings-body") as units:
                ui.label("単位").classes("text-sm ses-muted")
                self._units = Choices(UNIT_NAMES, self._select_unit)

            self._unit_note = ui.label().classes("text-xs ses-muted ses-at-settings-body").mark("unit-note")

        with ui.row().classes("items-center gap-x-4 gap-y-1 ses-at-settings-body") as items:
            self._items = {
                item: self._build_check(
                    ITEM_LABELS[item],
                    "ses-swatch",
                    f"background: var({css_variable(item)})",
                    item in self._settings.items,
                    self._change_items,
                )
                for item in ITEMS
            }
            self._windows_row = ui.row().classes("items-center gap-x-4 gap-y-1")
            self._windows: dict[int, ui.checkbox] = {}
            self._windows_unit: Unit | None = None

        with ui.row().classes("items-center gap-x-4 gap-y-1 text-sm ses-at-settings-body") as self._marks:
            with ui.row().classes("items-center gap-1"):
                ui.element("div").classes("ses-swatch ses-hatch")
                ui.label("一部だけの合計")
                # スマートフォンの画面でだけ、棒をまとめて描く（chart.py）
                ui.label("（棒が多いと省略）").classes("ses-phone-only")

            ui.label("× 値なし（欠損・算出不能）")
            ui.label("0 ゼロ（棒が多いと省略）")

        fold.add(units, self._unit_note, items, self._marks)

    def _build_check(
        self, label: str, sample_class: str, sample_style: str, value: bool, on_change: Callable[[], object]
    ) -> ui.checkbox:
        """表示する項目のチェックボックスを、凡例を兼ねた色や線の見本と一緒に作る。"""
        with ui.row().classes("items-center gap-1"):
            box = ui.checkbox(label, value=value, on_change=on_change).props("dense color=grey-8")
            ui.element("div").classes(sample_class).style(sample_style)

        return box

    def _build_visible_range(self) -> None:
        with ui.column().classes("w-full gap-1 ses-flat"):
            with ui.row().classes("w-full items-center gap-x-3 gap-y-1 ses-flat"):
                self._visible_state = ui.label().classes("text-sm font-bold ses-at-range").mark("visible-state")
                self._reset = ui.button("全体を表示", color=None, on_click=self._show_whole)
                self._reset.props("dense outline no-caps").classes("ses-button ses-at-reset")
                with ui.row().classes("items-center gap-1 ses-at-progress") as self._progress:
                    ui.spinner(size="sm")
                    ui.label("集計中…").classes("text-sm")

                self._progress.set_visibility(False)

            self._visible_period = ui.label().classes("text-sm font-bold ses-at-range").mark("visible-period")
            with ui.element("div").classes("grid grid-cols-2 sm:grid-cols-4 gap-x-4 ses-at-range"):
                self._visible_totals = {item: _build_visible_total() for item in Item}

    def _build_table(self) -> None:
        with ui.column().classes("w-full gap-1 ses-at-chart") as self._table_area:
            ui.label(
                "単位は kWh。（ ）は、データがある時間／全体の時間。平均の（ ）は、平均した期間のうちデータがある割合"
            ).classes("text-sm ses-muted")
            self._table = ui.table(rows=[], columns=[], row_key=PERIOD_COLUMN, pagination=_ROWS_PER_PAGE)
            self._table.classes("w-full ses-table").props("dense flat bordered :rows-per-page-options=[]")
            for name, template in TABLE_SLOTS.items():
                self._table.add_slot(name, template)

    # 操作

    def _change_settings(self, settings: Settings) -> None:
        self._settings = settings
        self._on_settings_change(settings)

    async def _refresh(self, *, resets_range: bool = False) -> None:
        """選択の変更を、操作部品と集計結果に反映する。

        Args:
            resets_range: 横軸か、グラフの表示範囲を変えるか。
        """
        if resets_range:
            self._epoch += 1

        self._scope = resolve_scope(self._source.period, self._settings, self._steps_back)
        self._show_controls()
        await self.draw()

    async def _select_span(self, span: Span) -> None:
        settings = self._settings
        if span is not settings.span:
            # 任意期間を初めて選んだときは、今の期間から始める
            custom = self._scope.period if span is Span.CUSTOM and settings.custom is None else settings.custom
            self._change_settings(replace(settings, span=span, custom=custom))
            self._steps_back = 0
        elif self._zoom is None:
            # 拡大していなければ、選んだときの期間（任意期間以外では、最新の期間）に戻す
            self._steps_back = 0

        await self._show_whole()

    async def _apply_custom(self) -> None:
        try:
            custom = parse_custom_period(str(self._first.value or ""), str(self._last.value or ""))
        except ValueError as error:
            self._custom_error.set_text(str(error))
            self._custom_error.set_visibility(True)
            return

        self._change_settings(replace(self._settings, custom=custom))
        self._steps_back = 0
        await self._show_whole()

    async def _move(self, steps_back: int) -> None:
        # 続けて押すと、ボタンが無効になる前の操作が届くことがある
        if self._scope.can_go_back if steps_back > 0 else self._scope.can_go_forward:
            self._steps_back += steps_back
            await self._show_whole()

    async def _show_whole(self) -> None:
        self._zoom = None
        self._custom_error.set_visibility(False)
        await self._refresh(resets_range=True)

    async def _select_unit(self, unit: Unit) -> None:
        if unit is not self._scope.unit and unit not in self._scope.unit_problems:
            units = {**self._settings.units, self._settings.span: unit}
            self._change_settings(replace(self._settings, units=units))
            await self._refresh(resets_range=True)

    async def _select_base(self, base: ComparisonBase) -> None:
        self._change_settings(replace(self._settings, base=base))
        await self._refresh()

    async def _select_mode(self, is_table: bool) -> None:
        self._change_settings(replace(self._settings, is_table=is_table))
        await self._refresh()

    async def _change_dark(self, event: ValueChangeEventArguments[bool | None]) -> None:
        self._dark.value = is_dark = bool(event.value)
        self._change_settings(replace(self._settings, is_dark=is_dark))
        await self._refresh()

    async def _change_items(self) -> None:
        items = frozenset(item for item, box in self._items.items() if box.value)
        self._change_settings(replace(self._settings, items=items))
        await self._refresh()

    async def _change_windows(self) -> None:
        days = frozenset(days for days, box in self._windows.items() if box.value)
        windows = {**self._settings.windows, self._scope.unit: days}
        self._change_settings(replace(self._settings, windows=windows))
        await self._refresh()

    async def _change_zoom(self, event: GenericEventArguments) -> None:
        percent = parse_zoom(event.args, self._epoch)
        if percent is None or self._view is None:
            return

        units = self._view.unit_periods
        bars = bars_from_percent(*percent, len(units))
        is_whole = bars == bars_from_period(units, None)
        self._zoom = None if is_whole else period_of_bars(units, bars, self._view.period)
        self._show_visible_range(self._view)
        # 見えている棒の数によって「0」の文字の有無が変わるときだけ、描き直す
        await self.draw()

    # 状態の反映

    def _show_controls(self) -> None:
        """集計を待たずに決まる、操作部品の状態を反映する。"""
        settings, scope = self._settings, self._scope
        self._spans.show(settings.span)
        self._custom.set_visibility(settings.span is Span.CUSTOM)
        if self._custom_period != scope.period:
            # 入力の途中で消さないよう、期間が変わったときだけ書き換える
            self._custom_period = scope.period
            self._first.value, self._last.value = (day.isoformat() for day in days_of(scope.period))

        self._back.set_enabled(scope.can_go_back)
        self._forward.set_enabled(scope.can_go_forward)
        self._period.set_text(f"{format_period(scope.period)}（{format_length(scope.period)}）")
        self._bases.show(scope.base, hidden=set(ComparisonBase) - set(scope.bases))
        self._base_row.set_visibility(bool(scope.bases))
        self._modes.show(settings.is_table)
        self._units.show(scope.unit, disabled=scope.unit_problems)
        self._unit_note.set_text(describe_unit_problems(scope.unit_problems) or "")
        self._marks.set_visibility(not settings.is_table)
        self._chart_area.set_visibility(not settings.is_table)
        self._table_area.set_visibility(settings.is_table)
        if self._windows_unit is not scope.unit:
            self._windows_unit = scope.unit
            self._show_windows(scope.unit)

    def _show_windows(self, unit: Unit) -> None:
        """集計単位で使える移動平均だけを並べる。"""
        self._windows_row.clear()
        with self._windows_row:
            self._windows = {
                days: self._build_check(
                    average_label(days),
                    "ses-line",
                    f"border-top-style: {LINE_STYLES[days]}",
                    days in self._settings.windows[unit],
                    self._change_windows,
                )
                for days in available_windows(unit)
            }
            note = describe_missing_windows(unit)
            if note is not None:
                ui.label(note).classes("text-xs ses-muted")

    def _show(self, request: _Request, drawing: _Drawing) -> None:
        if drawing.view is not self._view:
            self._view = drawing.view
            self._summary.clear()
            with self._summary:
                _build_summary(drawing.view)

        self._show_visible_range(drawing.view)
        if drawing.chart is not None:
            self._chart_area.style(f"--ses-readout-lines: {count_tip_lines(request.shown)}")
            # 拡大で「0」の文字の有無だけが変わったときは、触れている棒の値も変わらない
            keeps_tip = self._drawn is not None and replace(self._drawn, labels_zeros=request.labels_zeros) == request
            self._show_chart(drawing.view, drawing.chart, keeps_tip=keeps_tip)

        if drawing.table is not None:
            self._show_table(*drawing.table)
            # グラフに戻したときに、ECharts が前に触れた位置の値を出し直すのを防ぐ
            self._hide_tip()

    def _hide_tip(self) -> None:
        """グラフに触れたときの値と線を消す。"""
        if self._chart is not None:
            for action in HIDE_TIP_ACTIONS:
                self._chart.run_chart_method("dispatchAction", action)

    def _show_visible_range(self, view: DashboardView) -> None:
        bars = bars_from_period(view.unit_periods, self._zoom)
        period = period_of_bars(view.unit_periods, bars, view.period)
        visible = build_visible_range(period, view.period, total_items(self._source.data, period))
        self._visible_state.set_text(visible.state)
        self._visible_period.set_text(visible.period)
        self._reset.set_enabled(self._zoom is not None)
        for item, (total, note) in self._visible_totals.items():
            figure = visible.figures[item]
            total.set_text(f"{figure.label} {figure.value}")
            note.set_text(figure.note or "")

    def _show_table(self, columns: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
        # 項目や明暗だけが変わったときは、見ていたページのままにする
        if [row[PERIOD_COLUMN] for row in rows] != [row[PERIOD_COLUMN] for row in self._table.rows]:
            self._table.pagination = {"rowsPerPage": _ROWS_PER_PAGE, "page": 1}
            self._table.pagination_controls = len(rows) > _ROWS_PER_PAGE

        self._table.columns, self._table.rows = columns, rows

    def _show_chart(self, view: DashboardView, option: dict[str, Any], *, keeps_tip: bool) -> None:
        is_sent = self._sent_epoch == self._epoch
        set_visible_bars(option, None if is_sent else bars_from_period(view.unit_periods, self._zoom))
        self._sent_epoch = self._epoch
        if self._chart is not None:
            self._chart.options.clear()
            self._chart.options.update(option)
            self._chart.update()
            if not keeps_tip:
                # 範囲を変えると、触れたときの日付と値が別々の棒のものになり、項目を隠すと、隠した項目の値が残る
                self._hide_tip()

            return

        # 隠れている間に作ると大きさが決まらないため、最初にグラフを表示するときに作る
        with self._chart_area:
            chart = ui.echart(option).classes("w-full ses-chart")

        # 縦の指の動きは、チャートで止めずにページのスクロールへ渡す。
        # ツールチップは、チャートの中に収まる前に一瞬だけ右へはみ出す。はみ出しを切り取らないと、
        # スマートフォンではページの幅が広がり、触れるたびにスクロールの位置が動く
        chart.style(f"height: {CHART_HEIGHT}px; touch-action: pan-y; overflow: hidden")
        chart.on(
            "chart:datazoom",
            self._change_zoom,
            throttle=_ZOOM_INTERVAL_SECONDS,
            js_handler=build_zoom_handler(chart.id),
        )
        self._chart = chart


def _build_drawing(view: DashboardView | None, request: _Request) -> _Drawing:
    """描く内容を作る。別のスレッドで動くため、部品には触れない。"""
    scope = request.scope
    base = None if view is None or view.comparison is None else view.comparison[0]
    if view is None or (view.period, view.unit, base) != (scope.period, scope.unit, scope.base):
        view = build_view(request.source.data, scope.period, scope.unit, scope.base)

    if request.is_table:
        bars = bars_from_period(view.unit_periods, request.table_zoom)
        return _Drawing(view, None, build_table(view, request.shown, bars))

    chart = build_chart(
        view, request.shown, dark=request.is_dark, epoch=request.epoch, labels_zeros=request.labels_zeros
    )
    return _Drawing(view, chart, None)


def _build_visible_total() -> tuple[ui.label, ui.label]:
    with ui.column().classes("gap-0"):
        total = ui.label().classes("text-sm").mark("visible-total")
        # 欠損の有無で下のグラフが上下に動かないよう、高さを確保する
        note = ui.label().classes("text-xs ses-muted ses-note")

    return total, note


def _build_summary(view: DashboardView) -> None:
    summary = build_summary(view)
    with ui.row().classes("w-full items-start gap-x-8 gap-y-2 ses-at-main"):
        with ui.column().classes("gap-0"):
            ui.label(f"{summary.generation.label}　{summary.period}").classes("text-sm ses-muted")
            ui.label(summary.generation.value).classes("text-4xl font-bold").mark("generation")
            _build_note(summary.generation)

        with ui.column().classes("gap-0"):
            ui.label(summary.comparison.change).classes("text-xl font-bold").mark("change")
            if summary.comparison.reason is not None:
                ui.label(summary.comparison.reason).classes("text-sm")

            if summary.comparison.base is not None:
                ui.label(summary.comparison.base).classes("text-sm ses-muted")

            for note in summary.comparison.notes:
                ui.label(note).classes("text-sm")

    with ui.element("div").classes("grid grid-cols-3 gap-x-3 sm:gap-x-8 ses-at-others"):
        for figure in summary.others:
            with ui.column().classes("gap-0"):
                ui.label(figure.label).classes("text-sm ses-muted")
                ui.label(figure.value).classes("text-lg font-bold")
                _build_note(figure)


def _build_note(figure: Figure) -> None:
    if figure.note is not None:
        ui.label(figure.note).classes("text-xs ses-muted break-keep")
