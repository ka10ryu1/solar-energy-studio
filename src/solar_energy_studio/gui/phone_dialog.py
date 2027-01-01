"""LAN の端末で開くためのアドレスと PIN を、起動した PC の画面にだけ表示する。"""

import logging

from nicegui import ui

from solar_energy_studio.config import LAN_ADDRESS_ENV
from solar_energy_studio.lan_access import LanAccess, is_own_computer
from solar_energy_studio.pin_gate import format_wait

# PIN は、LAN の端末で間違いが続くと作り直される。開いている間は、この間隔で表示を合わせる
_REFRESH_SECONDS = 1.0

logger = logging.getLogger(__name__)


class PhoneDialog:
    """「スマホで開く」のボタンと、案内の画面。"""

    def __init__(self, access: LanAccess) -> None:
        """ボタンと、閉じた状態の案内を作る。PIN は、開くまでブラウザに送らない。"""
        self._access = access
        self._client = ui.context.client
        ui.button("スマホで開く", color=None, on_click=self._open).props("dense outline").classes("ses-button")
        with (
            ui.dialog().on_value_change(self._on_toggle) as self._dialog,
            ui.card().classes("w-full gap-3 ses-dialog"),
        ):
            ui.label("スマホで開く").classes("text-lg font-bold")
            if access.url is None:
                ui.label("LAN でのこの PC のアドレスが分からないため、スマホからは開けません。")
                ui.label(
                    f"この PC がネットワークにつながっているかと、.env の {LAN_ADDRESS_ENV} を確かめて、"
                    "アプリを起動し直してください。"
                )
            else:
                ui.label("1. スマホを、この PC と同じ LAN（自宅の Wi-Fi など）につなぎます。")
                ui.label("2. Safari などのブラウザで、次のアドレスを「http://」から入力して開きます。")
                ui.label(access.url).classes("text-lg font-bold break-all select-all").mark("lan-url")
                ui.label("3. 次の PIN を入力します。")
                self._pin = ui.label().classes("ses-pin").mark("lan-pin")
                self._lock = ui.label().classes("ses-caution font-bold").mark("lan-lock")
                ui.label(
                    "PIN は、アプリを起動するたびに変わります。一度入力したスマホでは、アプリを止めるまで、"
                    "入力し直さずに使えます。"
                ).classes("text-sm ses-muted")
                ui.label("つながらないときは、README の「iPhone で使う」を参照してください。").classes(
                    "text-sm ses-muted"
                )

            ui.button("閉じる", color=None, on_click=self._dialog.close).props("dense outline").classes(
                "ses-button self-end"
            )

        self._timer = ui.timer(_REFRESH_SECONDS, self._show, active=False, immediate=False)

    def _open(self) -> None:
        self._dialog.open()
        if self._access.url is not None:
            self._show()

    def _on_toggle(self) -> None:
        self._timer.active = self._dialog.value and self._access.url is not None
        if not self._dialog.value and self._access.url is not None:
            self._pin.set_text("")

    def _show(self) -> None:
        """今の PIN を表示する。画面を開いたときだけでなく、今つながっている相手も、起動した PC かを確かめる。"""
        environ = self._client.environ
        if environ is None or not is_own_computer(environ["asgi.scope"]):
            logger.warning("lan pin not shown: reason=not_own_computer")
            self._dialog.close()
            return

        seconds = self._access.locked_seconds
        self._pin.set_text(self._access.pin)
        self._lock.set_text(
            f"PIN の間違いが続いたため、入力を止めています。あと{format_wait(seconds)}で再開します。" if seconds else ""
        )
        self._lock.set_visibility(seconds > 0)
