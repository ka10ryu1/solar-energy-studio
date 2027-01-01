"""「スマホで開く」のテスト。PIN を、起動した PC の画面にだけ表示することを確かめる。"""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import pytest
from analytics_helpers import data, hours
from gui_helpers import steady
from nicegui import ui
from nicegui.testing import User, user_simulation
from page_helpers import Browser, button_texts, choose, demo_store, ready, see, text_of, wait_until, warnings

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.page import create_root
from solar_energy_studio.lan_access import LanAccess

pytestmark = pytest.mark.anyio

URL = "http://192.168.0.10:8080/"
BUTTON = "スマホで開く"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def values() -> EnergyData:
    return data(steady(hours("2030/03/01 00:00", "2030/03/03 00:00")))


@asynccontextmanager
async def open_page(access: LanAccess | None, page_host: str, socket_host: str | None = None) -> AsyncGenerator[User]:
    """画面を読み込んだ相手の Host と、画面と通信する相手の Host を指定して開く。接続元は、どちらも 127.0.0.1。"""
    async with user_simulation(create_root(ready(demo_store(values())), access)) as user:
        Browser().attach(user)
        user.http_client.base_url = f"http://{page_host}:8080"
        await user.open("/")
        assert user.client is not None
        headers = [(b"host", f"{socket_host or page_host}:8080".encode())]
        scope = {"type": "websocket", "client": ("127.0.0.1", 50000), "headers": headers}
        user.client.environ = {"asgi.scope": scope}
        await see(user, "表示中の範囲（選んだ期間の全体）")
        yield user


def sent_text(user: User) -> str:
    """ブラウザに送る、すべての部品の内容を返す。"""
    assert user.client is not None
    return json.dumps([element._to_dict() for element in user.client.elements.values()], default=str)


def is_open(user: User) -> bool:
    return bool(next(iter(user.find(ui.dialog).elements)).value)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
async def test_address_and_pin_are_shown_on_this_computer(host: str) -> None:
    access = LanAccess(URL)
    async with open_page(access, host) as user:
        # 開くまでは、PIN をブラウザに送らない
        assert access.pin not in sent_text(user)

        choose(user, BUTTON)

        assert text_of(user, "lan-url") == URL
        assert text_of(user, "lan-pin") == access.pin

        choose(user, "閉じる")
        await wait_until(lambda: access.pin not in sent_text(user))


async def test_new_pin_and_lock_are_shown_while_open() -> None:
    access = LanAccess(URL)
    async with open_page(access, "127.0.0.1") as user:
        choose(user, BUTTON)
        first_pin = access.pin

        for _ in range(5):
            access.verify("")

        await wait_until(lambda: text_of(user, "lan-pin") != first_pin)
        assert text_of(user, "lan-pin") == access.pin
        assert "入力を止めています。あと" in text_of(user, "lan-lock")


@pytest.mark.parametrize("access", [None, LanAccess(URL)])
async def test_button_is_not_shown_without_lan_or_on_other_device(access: LanAccess | None) -> None:
    async with open_page(access, "127.0.0.1" if access is None else "192.168.0.10") as user:
        assert BUTTON not in button_texts(user)
        assert "192.168" not in sent_text(user)


async def test_pin_is_not_sent_to_device_connected_to_page_of_this_computer(caplog: pytest.LogCaptureFixture) -> None:
    access = LanAccess(URL)
    async with open_page(access, "127.0.0.1", "192.168.0.10") as user:
        choose(user, BUTTON)
        await wait_until(lambda: warnings(caplog))

        assert warnings(caplog) == ["lan pin not shown: reason=not_own_computer"]
        assert access.pin not in sent_text(user)


async def test_reason_is_shown_without_lan_address() -> None:
    access = LanAccess(None)
    async with open_page(access, "127.0.0.1") as user:
        choose(user, BUTTON)

        await see(user, "LAN でのこの PC のアドレスが分からないため、スマホからは開けません。")
        assert access.pin not in sent_text(user)
