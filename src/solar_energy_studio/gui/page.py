"""画面の入口。データの準備と、ブラウザに保存した設定の読み込みを待って、ダッシュボードを作る。"""

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import Future

from nicegui import Event, ui

from solar_energy_studio.gui.browser_storage import load_settings, save_settings
from solar_energy_studio.gui.controls import CONTROLS_CSS, Choices, Fold
from solar_energy_studio.gui.dashboard import Dashboard
from solar_energy_studio.gui.export_menu import ExportMenu
from solar_energy_studio.gui.import_dialog import ImportDialog
from solar_energy_studio.gui.palette import build_css_variables
from solar_energy_studio.gui.phone import PHONE_CSS
from solar_energy_studio.gui.phone_dialog import PhoneDialog
from solar_energy_studio.gui.settings import Settings
from solar_energy_studio.lan_access import LanAccess, is_own_computer
from solar_energy_studio.loading import describe_failure
from solar_energy_studio.models import SOURCE_LABELS, SourceKind
from solar_energy_studio.store import EnergyStore, LoadedSource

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
.ses-date { width: 8.75rem; }
.ses-note { min-height: 1rem; }
.ses-table td { font-variant-numeric: tabular-nums; }
.ses-dialog { max-width: 36rem; background: var(--ses-surface); color: var(--ses-text); }
.ses-facts { display: grid; grid-template-columns: minmax(6rem, auto) 1fr; gap: 4px 16px; margin: 0; }
.ses-facts dd { margin: 0; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.ses-caution { border-left: 4px solid currentColor; padding-left: 8px; }
.ses-pin { font-size: 2.5rem; font-weight: 700; line-height: 1.2; letter-spacing: 0.15em; }
.ses-problems { max-height: 40vh; overflow-y: auto; flex-wrap: nowrap; }
"""


def create_root(loaded: Future[EnergyStore], access: LanAccess | None = None) -> Callable[[], Awaitable[None]]:
    """ブラウザが開くたびに画面を作る関数を返す。データの準備が終わっていなければ、終わるまで処理中と表示する。

    Args:
        loaded: データの準備の結果。
        access: LAN の端末に求める PIN。LAN に公開しなければ None。
    """
    # 取り込みで集計元が変わったことを、開いているすべての画面に知らせる
    data_changed: Event[[]] = Event()

    async def root() -> None:
        ui.add_css(build_css_variables() + _CSS + CONTROLS_CSS + PHONE_CSS)
        ui.on_exception(_notify_error)
        with ui.row().classes("w-full items-center gap-x-4 gap-y-1 ses-flat") as header:
            badge = ui.label().classes("ses-badge ses-at-badge").mark("source")
            badge.set_visibility(False)
            ui.label("Solar Energy Studio").classes("text-lg font-bold max-sm:hidden ses-wide-only")

        client = ui.context.client
        if not loaded.done():
            with ui.row().classes("items-center") as progress:
                ui.spinner(size="md")
                ui.label("データを準備しています…")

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

        store = loaded.result()
        if not store.sources:
            ui.label("表示できるデータがありません。")
            return

        settings = await load_settings(client)
        if client.is_deleted:
            return

        screen = _Screen(store, settings, header, badge, data_changed)
        # LAN の端末には、認証済みでも PIN を見せないため、ボタンも作らない
        if access is not None and is_own_computer(client.request.scope):
            with screen.menu:
                PhoneDialog(access)

        await screen.draw()

    return root


class _Screen:
    """表示する計測元の選択と、取り込み・書き出しを、ダッシュボードにつなぐ。"""

    def __init__(
        self, store: EnergyStore, settings: Settings, header: ui.row, badge: ui.label, data_changed: Event[[]]
    ) -> None:
        self._store = store
        self._data_changed = data_changed
        # 利用者が選んだか、取り込んだ計測元。なければ、実データを優先して表示する
        self._chosen: SourceKind | None = None
        client = ui.context.client
        importing = ImportDialog(store, self._on_saved)

        def start_import() -> None:
            # 取り込んだ結果がすぐ見えるように、メニューを残さない
            self._fold.close()
            importing.open()

        with header:
            self._fold = Fold("メニュー")
            self._fold.classes("ses-at-menu")
            backdrop = ui.element("div").classes("ses-backdrop").on("click", self._fold.close)
            self.menu = ui.element("div").classes("ses-menu")
            self._fold.add(backdrop, self.menu)

        with self.menu:
            self._kinds = Choices(SOURCE_LABELS, self._select)
            with ui.row().classes("gap-1"):
                ui.button("取り込み", color=None, on_click=start_import).props("dense outline").classes("ses-button")
                ExportMenu(store, lambda: (self._dashboard.source, self._dashboard.scope))

        source = self._find_source()
        self._dashboard = Dashboard(source, settings, self.menu, badge, lambda changed: save_settings(client, changed))
        data_changed.subscribe(self._refresh)

    async def draw(self) -> None:
        """最初の集計結果を表示する。"""
        await self._dashboard.draw()

    def _find_source(self) -> LoadedSource:
        """表示する計測元を決め、選択のボタンに反映する。選べるのは、表示できる値があるものだけにする。"""
        sources = self._store.sources
        kind = self._chosen if self._chosen in sources else next(iter(sources))
        self._kinds.show(kind)
        self._kinds.set_visibility(len(sources) > 1)
        return sources[kind]

    async def _select(self, kind: SourceKind) -> None:
        self._fold.close()
        self._chosen = kind
        await self._refresh()

    def _on_saved(self, kind: SourceKind) -> None:
        # 取り込んだ画面では、結果がすぐ見えるように、取り込んだ計測元を表示する
        self._chosen = kind
        self._data_changed.emit()

    async def _refresh(self) -> None:
        """表示する計測元を決め直し、変わっていれば描き直す。"""
        source = self._find_source()
        if source != self._dashboard.source:
            await self._dashboard.change_source(source)


def _notify_error() -> None:
    # ログへの記録は、NiceGUI が行う
    ui.notify("処理に失敗しました。画面を読み込み直してください。", type="negative")
