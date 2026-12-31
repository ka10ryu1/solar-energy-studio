"""画面のテスト。ブラウザは使わず、NiceGUI の標準のテスト機能で操作する。"""

import asyncio
import gc
import logging
from collections.abc import AsyncGenerator
from concurrent.futures import Future
from contextlib import asynccontextmanager
from typing import Any

import pytest
from analytics_helpers import data, days, hours
from gui_helpers import steady
from nicegui import Client, ui
from nicegui.testing import User, user_simulation

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.chart import CHART_HEIGHT
from solar_energy_studio.gui.page import create_root
from solar_energy_studio.storage.database import StorageError

# anyio は NiceGUI の依存関係に含まれ、非同期のテストを実行する機能を持つ
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def ready(values: EnergyData) -> Future[EnergyData]:
    loaded: Future[EnergyData] = Future()
    loaded.set_result(values)
    return loaded


@asynccontextmanager
async def open_page(loaded: Future[EnergyData]) -> AsyncGenerator[User]:
    async with user_simulation(create_root(loaded)) as user:
        await user.open("/")
        yield user


def february_and_march() -> EnergyData:
    """2030 年 2・3 月。毎時、発電 300・消費 500・売電 100・買電 400 Wh で、3/31 の昼に 2 時間の欠損がある。"""
    return data(
        steady(hours("2030/02/01 00:00", "2030/03/31 12:00")),
        steady(hours("2030/03/31 14:00", "2030/04/01 00:00")),
    )


def options_of(user: User, label: str) -> list[str]:
    """label を含む、横並びの選択肢を返す。"""
    (toggle,) = user.find(kind=ui.toggle, content=label).elements
    return [option["label"] for option in toggle.props["options"]]


def choose(user: User, label: str) -> None:
    user.find(kind=ui.toggle, content=label).trigger("update:model-value", options_of(user, label).index(label))


def chart_options(user: User) -> dict[str, Any]:
    (chart,) = user.find(ui.echart).elements
    return chart.options


def rows(user: User) -> list[dict[str, Any]]:
    (table,) = user.find(ui.table).elements
    return table.rows


async def test_first_view_is_month_by_day_compared_with_previous_year() -> None:
    async with open_page(ready(february_and_march())) as user:
        await user.should_see("架空データを表示中")
        # 742 時間 × 300 Wh
        await user.should_see("222.60 kWh")
        await user.should_see("発電量　2030/3/1〜3/31（31日間）")
        await user.should_see("データは 742/744時間（99.7%）")
        await user.should_see("前年同期比 算出不能")
        await user.should_see("比較には 90% 以上のデータが必要です（前年同期は 0.0%）")
        for total in ("371.00 kWh", "74.20 kWh", "296.80 kWh"):
            await user.should_see(total)

        assert len(chart_options(user)["xAxis"][0]["data"]) == 31
        await user.should_not_see(ui.table)


async def test_comparison_with_different_length_shows_daily_means() -> None:
    async with open_page(ready(february_and_march())) as user:
        choose(user, "前月")

        # 201.60 kWh から 222.60 kWh へ
        await user.should_see("前月比 ▲ +10.4%（+21.00 kWh）")
        await user.should_see("日数が違います：選択期間 31日間、比較元 28日間")
        await user.should_see("1日あたりの平均：選択期間 7.20 kWh、比較元 7.20 kWh")


async def test_changing_period_updates_summary_chart_and_comparisons() -> None:
    async with open_page(ready(february_and_march())) as user:
        choose(user, "1週間")
        choose(user, "前週")
        await user.should_see("発電量　2030/3/25〜3/31（7日間）")
        await user.should_see("前週比 ▼ -1.2%（-0.60 kWh）")
        assert len(chart_options(user)["xAxis"][0]["data"]) == 7

        # 1 年では前週と比べられないため、前年同期に戻る
        choose(user, "1年")
        await user.should_see("前年同期比 算出不能")
        assert options_of(user, "前年同期") == ["前年同期"]
        assert "1週間ごと" in chart_options(user)["title"][0]["text"]


async def test_moving_average_choice_is_kept_for_each_unit() -> None:
    def selected() -> set[str]:
        return {
            name
            for name, is_selected in chart_options(user)["legend"]["selected"].items()
            if is_selected and name.startswith("発電 ")
        }

    async with open_page(ready(february_and_march())) as user:
        assert selected() == {"発電 7日平均", "発電 30日平均"}
        user.find(kind=ui.checkbox, content="30日平均").click()
        assert selected() == {"発電 7日平均"}

        choose(user, "1年")
        assert selected() == {"発電 30日平均", "発電 90日平均"}

        choose(user, "1週間")
        assert selected() == {"発電 7日平均"}


async def test_table_shows_same_values_as_chart_for_chosen_items() -> None:
    async with open_page(ready(february_and_march())) as user:
        choose(user, "数値一覧")
        await user.should_see(ui.table)
        await user.should_not_see(ui.echart)
        for label in ("消費", "売電", "買電", "充電（推計）", "放電（推計）", "7日平均", "30日平均"):
            user.find(kind=ui.checkbox, content=label).click()

        assert rows(user)[-2:] == [
            {"period": "2030/3/30（土）", "generation": "7.20"},
            {"period": "2030/3/31（日）", "generation": "6.60（22/24時間）"},
        ]

        choose(user, "グラフ")
        await user.should_see(ui.echart)
        generation = chart_options(user)["series"][0]["data"]
        assert [bar["value"] for bar in generation[-2:]] == [7.2, 6.6]


async def test_dark_mode_changes_page_and_chart() -> None:
    async with open_page(ready(february_and_march())) as user:
        before = chart_options(user)["title"][0]["textStyle"]["color"]
        user.find(ui.switch).click()

        (dark,) = user.find(ui.dark_mode).elements
        assert dark.value is True
        assert chart_options(user)["title"][0]["textStyle"]["color"] != before


async def test_vertical_swipe_on_chart_is_left_to_page() -> None:
    async with open_page(ready(february_and_march())) as user:
        (chart,) = user.find(ui.echart).elements

        assert chart.style["touch-action"] == "pan-y"
        assert chart.style["height"] == f"{CHART_HEIGHT}px"


async def test_whole_period_missing_is_not_shown_as_zero() -> None:
    values = data(steady(days("2030/03/01", "2030/03/31"), generation=None))
    async with open_page(ready(values)) as user:
        await user.should_see("欠損")
        await user.should_see("データは 0/744時間（0.0%）")
        assert {bar["text"] for bar in chart_options(user)["series"][0]["data"]} == {"欠損"}


async def test_message_is_shown_without_data() -> None:
    async with open_page(ready(data([]))) as user:
        await user.should_see("表示できるデータがありません。")
        await user.should_see("架空データを表示中")
        await user.should_not_see(ui.echart)


async def test_progress_is_shown_until_data_is_ready() -> None:
    loaded: Future[EnergyData] = Future()
    loaded.set_running_or_notify_cancel()
    async with open_page(loaded) as user:
        await user.should_see("データを準備しています…")
        await user.should_see(ui.spinner)

        loaded.set_result(february_and_march())

        await user.should_see("222.60 kWh")
        await user.should_not_see("データを準備しています…")


async def test_load_failure_before_opening_shows_reason() -> None:
    loaded: Future[EnergyData] = Future()
    loaded.set_exception(StorageError("データの保存先の空き容量が足りません"))
    async with open_page(loaded) as user:
        await user.should_see("データを準備できませんでした。データの保存先の空き容量が足りません。")
        await user.should_see("アプリを終了します。")


async def test_load_failure_while_waiting_does_not_leak_details(caplog: pytest.LogCaptureFixture) -> None:
    loaded: Future[EnergyData] = Future()
    loaded.set_running_or_notify_cancel()
    with caplog.at_level(logging.INFO):
        async with open_page(loaded) as user:
            await user.should_see("データを準備しています…")

            loaded.set_exception(OSError("/home/someone/secret.sqlite3"))

            await user.should_see("データを準備できませんでした。想定外のエラーが起きました（OSError）。")
            await user.should_not_see("secret")
            # 取り出されなかった例外は、待っていた Future が破棄されるときに asyncio がログに出す
            gc.collect()

    # caplog.text には、traceback も含まれる
    assert "secret" not in caplog.text
    assert "never retrieved" not in caplog.text


@pytest.mark.parametrize("is_connected", [True, False])
async def test_page_deleted_while_waiting_ends_quietly(caplog: pytest.LogCaptureFixture, is_connected: bool) -> None:
    """準備中に閉じた画面や、接続しない要求（curl など）で作られた画面は、片付けられた後に部品へ触れない。"""
    loaded: Future[EnergyData] = Future()
    loaded.set_running_or_notify_cancel()
    async with open_page(loaded) as user:
        await user.should_see("データを準備しています…")
        client = user.client
        assert client is not None
        if not is_connected:
            opened = set(Client.instances)
            await user.http_client.get("/")
            (client_id,) = set(Client.instances) - opened
            client = Client.instances[client_id]
            assert not client.has_socket_connection

        client.delete()
        await asyncio.sleep(0.05)
        loaded.set_result(february_and_march())
        await asyncio.sleep(0.05)

    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING] == []


async def test_unexpected_error_is_notified(monkeypatch: pytest.MonkeyPatch) -> None:
    async with open_page(ready(february_and_march())) as user:
        monkeypatch.setattr("solar_energy_studio.gui.page.build_view", lambda *_: 1 / 0)
        choose(user, "1週間")

        await user.should_see("処理に失敗しました。画面を読み込み直してください。")
