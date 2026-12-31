"""画面の入口。データの準備と、ブラウザに保存した設定の読み込みを待って、ダッシュボードを作る。"""

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import Future

from nicegui import ui

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.browser_storage import load_settings, save_settings
from solar_energy_studio.gui.controls import CONTROLS_CSS
from solar_energy_studio.gui.dashboard import Dashboard
from solar_energy_studio.gui.palette import build_css_variables
from solar_energy_studio.loading import describe_failure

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
@media (max-width: 599px) {
  .ses-choices.ses-spans { display: grid; grid-template-columns: repeat(4, 1fr); width: 100%; } }
.ses-date { width: 8.75rem; }
.ses-note { min-height: 1rem; }
.ses-table td { font-variant-numeric: tabular-nums; }
"""


def create_root(loaded: Future[EnergyData]) -> Callable[[], Awaitable[None]]:
    """ブラウザが開くたびに画面を作る関数を返す。データの準備が終わっていなければ、終わるまで処理中と表示する。"""

    async def root() -> None:
        ui.add_css(build_css_variables() + _CSS + CONTROLS_CSS)
        ui.on_exception(_notify_error)
        with ui.row().classes("w-full items-center gap-x-4 gap-y-1") as header:
            ui.label("架空データを表示中").classes("ses-badge")
            ui.label("Solar Energy Studio").classes("text-lg font-bold max-sm:hidden")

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

        data = loaded.result()
        if data.period is None:
            ui.label("表示できるデータがありません。")
            return

        settings = await load_settings(client)
        if client.is_deleted:
            return

        dashboard = Dashboard(data, data.period, settings, header, lambda changed: save_settings(client, changed))
        await dashboard.draw()

    return root


def _notify_error() -> None:
    # ログへの記録は、NiceGUI が行う
    ui.notify("処理に失敗しました。画面を読み込み直してください。", type="negative")
