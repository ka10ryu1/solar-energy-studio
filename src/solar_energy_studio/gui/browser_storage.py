"""表示設定を、ブラウザの localStorage に保存する。

NiceGUI の app.storage は、サーバー側のファイルか署名用の秘密鍵が要るため使わない。
"""

import json
import logging

from nicegui import Client

from solar_energy_studio.gui.settings import Settings, dump_settings, parse_settings

_KEY = json.dumps("solar-energy-studio.settings")
# 重い画面を描いている間は、ブラウザの返事が遅れる
_TIMEOUT_SECONDS = 5.0

logger = logging.getLogger(__name__)


async def load_settings(client: Client) -> Settings:
    """保存した設定を読む。保存されていないか、読めなければ既定値を返す。画面とつながるまで待つ。"""
    try:
        raw = await client.run_javascript(f"localStorage.getItem({_KEY})", timeout=_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning("settings ignored: reason=timeout")
        return Settings()

    return parse_settings(raw)


def save_settings(client: Client, settings: Settings) -> None:
    """設定を保存する。同時に開いている画面では、最後に変えた画面の設定が残る。"""
    client.run_javascript(f"localStorage.setItem({_KEY}, {json.dumps(dump_settings(settings))})")
