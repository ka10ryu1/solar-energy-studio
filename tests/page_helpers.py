"""画面のテストで共有する、NiceGUI の標準のテスト機能での操作と確認。ブラウザは使わない。"""

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import Future
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User, UserInteraction, user_simulation

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.page import create_root
from solar_energy_studio.models import SourceKind
from solar_energy_studio.store import EnergyStore

# 遅い PC や CI でも集計が終わる時間。早く終われば、待たずに次へ進む
TIMEOUT_SECONDS = 20.0


def demo_store(values: EnergyData) -> EnergyStore:
    """架空データだけを読み込んだ状態を返す。DB は使わない。"""
    return EnergyStore(Path("unused"), {SourceKind.DEMO: values})


def ready(store: EnergyStore) -> Future[EnergyStore]:
    loaded: Future[EnergyStore] = Future()
    loaded.set_result(store)
    return loaded


class Browser:
    """localStorage だけを持つ、ブラウザの代わり。"""

    def __init__(self, saved: str | None = None) -> None:
        self.saved = saved

    def attach(self, user: User) -> None:
        user.javascript_rules[re.compile(r"localStorage\.getItem\(.+\)")] = lambda _: self.saved
        user.javascript_rules[re.compile(r'localStorage\.setItem\("[^"]+", (.+)\)')] = self._save

    def _save(self, match: re.Match[str]) -> None:
        self.saved = json.loads(match[1])


@asynccontextmanager
async def open_page(loaded: Future[EnergyStore], browser: Browser | None = None) -> AsyncGenerator[User]:
    async with user_simulation(create_root(loaded)) as user:
        (browser or Browser()).attach(user)
        await user.open("/")
        yield user


async def wait_until(condition: Callable[[], object]) -> None:
    """別のスレッドでの集計が終わり、画面に反映されるまで待つ。"""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while not condition():
        assert time.monotonic() < deadline, "画面が、期待した状態になりませんでした"
        await asyncio.sleep(0.01)


async def see(user: User, target: str | type[ui.element]) -> None:
    """文字か部品が現れるまで待つ。

    標準の `should_see` は 0.1 秒おきに 3 回しか確かめず、PC の負荷が高いと集計に間に合わない。
    """

    def is_visible() -> bool:
        try:
            user.find(target)
        except AssertionError:
            return False

        return True

    try:
        await wait_until(is_visible)
    except AssertionError:
        # 画面の内容を添えて失敗させる
        user.find(target)


def button(user: User, label: str) -> ui.button:
    """文字か、読み上げ用の名前が label と一致する、表示中のボタンを返す。"""
    buttons = user.find(ui.button).elements
    (found,) = [item for item in buttons if label in (item.text, item.props.get("aria-label"))]
    return found


def button_texts(user: User) -> set[str]:
    return {item.text for item in user.find(ui.button).elements}


def is_pressed(user: User, label: str) -> bool:
    return bool(button(user, label).props["aria-pressed"] == "true")


def choose(user: User, label: str) -> None:
    target = button(user, label)
    assert target.enabled
    UserInteraction(user, {target}, None).click()


def text_of(user: User, marker: str) -> str:
    (label,) = user.find(kind=ui.label, marker=marker).elements
    return str(label.text)


def chart_options(user: User) -> dict[str, Any]:
    (chart,) = user.find(ui.echart).elements
    return chart.options


def bar_count(user: User) -> int:
    return len(chart_options(user)["xAxis"][0]["data"])


def zoom_in_browser(user: User, first: int, last: int, epoch: int | None = None) -> None:
    """first から last 番目の棒までを表示する拡大の通知を送る。"""
    intervals = bar_count(user) - 1
    args = [first / intervals * 100, last / intervals * 100, chart_options(user)["epoch"] if epoch is None else epoch]
    user.find(ui.echart).trigger("chart:datazoom", args)


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
