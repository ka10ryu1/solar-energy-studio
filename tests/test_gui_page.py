"""画面のテスト。ブラウザは使わず、NiceGUI の標準のテスト機能で操作する。"""

import asyncio
import gc
import json
import logging
import threading
from collections.abc import AsyncGenerator, Callable, Generator, Iterator
from concurrent.futures import Future
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from analytics_helpers import data, day, days, hours
from gui_helpers import steady
from nicegui import Client, ui
from nicegui.testing import User, user_simulation
from page_helpers import (
    Browser,
    bar_count,
    button,
    button_texts,
    chart_options,
    choose,
    demo_store,
    is_pressed,
    open_page,
    ready,
    see,
    text_of,
    wait_until,
    warnings,
    zoom_in_browser,
)

from solar_energy_studio.analytics.periods import ComparisonBase, Period, Unit
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.chart import CHART_HEIGHT
from solar_energy_studio.gui.page import create_root
from solar_energy_studio.gui.palette import DARK
from solar_energy_studio.gui.view import DashboardView, build_view
from solar_energy_studio.models import Reading, SourceKind
from solar_energy_studio.storage.database import StorageError
from solar_energy_studio.store import EnergyStore

# anyio は NiceGUI の依存関係に含まれ、非同期のテストを実行する機能を持つ
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module", autouse=True)
def _skip_existing_objects_in_gc() -> Generator[None]:
    """NiceGUI は画面を作るたびに gc.collect を 2 回呼ぶ。読み込み済みのモジュールなどを、毎回調べさせない。"""
    gc.freeze()
    yield
    gc.unfreeze()


@asynccontextmanager
async def open_dashboard(values: EnergyData, browser: Browser | None = None) -> AsyncGenerator[User]:
    """最初の集計結果が表示されるまで待つ。"""
    async with open_page(ready(demo_store(values)), browser) as user:
        await see(user, "表示中の範囲（選んだ期間の全体）")
        yield user


def february_and_march() -> EnergyData:
    """2030 年 2・3 月。毎時、発電 300・消費 500・売電 100・買電 400 Wh で、3/31 の昼に 2 時間の欠損がある。"""
    return data(
        steady(hours("2030/02/01 00:00", "2030/03/31 12:00")),
        steady(hours("2030/03/31 14:00", "2030/04/01 00:00")),
    )


def sent_range(user: User) -> tuple[int, int] | None:
    """Python がグラフへ送った表示範囲を返す。ブラウザが持つ範囲を保たせる場合は None。"""
    zoom = chart_options(user)["dataZoom"][0]
    return (zoom["startValue"], zoom["endValue"]) if "startValue" in zoom else None


def rows(user: User) -> list[dict[str, Any]]:
    (table,) = user.find(ui.table).elements
    return table.rows


async def test_first_view_is_month_by_day_compared_with_previous_year() -> None:
    async with open_dashboard(february_and_march()) as user:
        await see(user, "架空データを表示中")
        # 742 時間 × 300 Wh
        await see(user, "222.60 kWh")
        await see(user, "発電量　2030/3/1〜3/31（31日間）")
        await see(user, "データは 742/744時間（99.7%）")
        await see(user, "前年同期比 算出不能")
        await see(user, "比較には 90% 以上のデータが必要です（前年同期は 0.0%）")
        for total in ("371.00 kWh", "74.20 kWh", "296.80 kWh"):
            await see(user, total)

        assert bar_count(user) == 31
        assert sent_range(user) == (0, 30)
        await user.should_not_see(ui.table)


async def test_comparison_with_different_length_shows_daily_means() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "前月")

        # 201.60 kWh から 222.60 kWh へ
        await see(user, "前月比 ▲ +10.4%（+21.00 kWh）")
        await see(user, "日数が違います：選択期間 31日間、比較元 28日間")
        await see(user, "1日あたりの平均：選択期間 7.20 kWh、比較元 7.20 kWh")


async def test_changing_period_updates_summary_chart_and_comparisons() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "1週間")
        await see(user, "発電量　2030/3/25〜3/31（7日間）")
        choose(user, "前週")
        await see(user, "前週比 ▼ -1.2%（-0.60 kWh）")
        assert bar_count(user) == 7

        # 1 年では前週と比べられないため、前年同期と比べる
        choose(user, "1年")
        await see(user, "前年同期比 算出不能")
        assert button_texts(user) & {"前日", "前週", "前月", "前年同期"} == {"前年同期"}
        assert "1週間ごと" in chart_options(user)["title"][0]["text"]

        # 使える期間に戻れば、選んでいた比較対象に戻る
        choose(user, "1週間")
        await see(user, "前週比 ▼ -1.2%（-0.60 kWh）")


async def test_period_without_comparison_shows_reason() -> None:
    async with open_dashboard(data(steady(days("2028/12/01", "2030/03/31")))) as user:
        choose(user, "全期間")

        await see(user, "比較 算出不能")
        await see(user, "1年より長い期間は、前年同期と重なるため比べられません")
        assert "前年同期" not in button_texts(user)


async def test_moving_average_choice_is_kept_for_each_unit() -> None:
    def selected() -> set[str]:
        return {
            name
            for name, is_selected in chart_options(user)["legend"]["selected"].items()
            if is_selected and name.startswith("発電 ")
        }

    async with open_dashboard(february_and_march()) as user:
        assert selected() == {"発電 7日平均", "発電 30日平均"}
        user.find(kind=ui.checkbox, content="30日平均").click()
        await wait_until(lambda: selected() == {"発電 7日平均"})

        choose(user, "1年")
        await wait_until(lambda: selected() == {"発電 30日平均", "発電 90日平均"})

        choose(user, "月")
        await wait_until(lambda: selected() == {"発電 90日平均"})
        await user.should_not_see(kind=ui.checkbox, content="30日平均")

        choose(user, "1週間")
        await wait_until(lambda: selected() == {"発電 7日平均"})


async def test_table_shows_same_values_as_chart_for_chosen_items() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "数値一覧")
        await see(user, ui.table)
        await user.should_not_see(ui.echart)
        for label in ("消費", "売電", "買電", "充電（推計）", "放電（推計）", "7日平均", "30日平均"):
            user.find(kind=ui.checkbox, content=label).click()

        await wait_until(lambda: [list(row) for row in rows(user)[:1]] == [["period", "short_period", "generation"]])
        assert rows(user)[-2:] == [
            {"period": "2030/3/30（土）", "short_period": "2030年\n3/30 土", "generation": "7.20"},
            {"period": "2030/3/31（日）", "short_period": "2030年\n3/31 日", "generation": "6.60（22/24時間）"},
        ]

        choose(user, "グラフ")
        await see(user, ui.echart)
        generation = chart_options(user)["series"][0]["data"]
        assert [bar["value"] for bar in generation[-2:]] == [7.2, 6.6]


async def test_long_table_is_split_into_pages() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "数値一覧")
        await see(user, ui.table)
        (table,) = user.find(ui.table).elements
        await wait_until(lambda: len(rows(user)) == 31)
        assert table.pagination_controls is False

        choose(user, "時間")
        await wait_until(lambda: len(rows(user)) == 744)
        assert table.pagination_controls is True
        assert table.pagination == {"rowsPerPage": 100, "page": 1}


async def test_table_page_is_kept_unless_periods_change() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "1週間")
        choose(user, "数値一覧")
        await see(user, ui.table)
        choose(user, "時間")
        await wait_until(lambda: len(rows(user)) == 168)
        (table,) = user.find(ui.table).elements
        user.find(ui.table).trigger("update:pagination", {"rowsPerPage": 100, "page": 2})
        assert table.pagination["page"] == 2

        # 並ぶ期間が同じなら、列・明暗・比較対象を変えても、グラフと往復しても、見ていたページのままにする
        user.find(ui.switch).click()
        choose(user, "前週")
        await see(user, "前週比 ▼ -1.2%（-0.60 kWh）")
        choose(user, "グラフ")
        await see(user, ui.echart)
        choose(user, "数値一覧")
        await see(user, ui.table)
        user.find(kind=ui.checkbox, content="消費").click()
        await wait_until(lambda: "consumption" not in rows(user)[0])
        assert table.pagination["page"] == 2

        # 行の数が同じでも、期間が変われば 1 ページ目に戻す
        choose(user, "前の期間")
        await wait_until(lambda: rows(user)[0]["period"].startswith("2030/3/18"))
        assert len(rows(user)) == 168
        assert table.pagination["page"] == 1


async def test_dark_mode_changes_page_and_chart() -> None:
    async with open_dashboard(february_and_march()) as user:
        before = chart_options(user)["title"][0]["textStyle"]["color"]
        user.find(ui.switch).click()

        await wait_until(lambda: chart_options(user)["title"][0]["textStyle"]["color"] != before)
        (dark,) = user.find(ui.dark_mode).elements
        assert dark.value is True


async def test_vertical_swipe_on_chart_is_left_to_page() -> None:
    async with open_dashboard(february_and_march()) as user:
        (chart,) = user.find(ui.echart).elements

        assert chart.style["touch-action"] == "pan-y"
        assert chart.style["overflow"] == "hidden"
        assert chart.style["height"] == f"{CHART_HEIGHT}px"


async def test_zoom_shows_range_and_totals_without_changing_summary() -> None:
    def totals() -> list[str]:
        return [label.text for label in user.find(kind=ui.label, marker="visible-total").elements]

    async with open_dashboard(february_and_march()) as user:
        await see(user, "表示中の範囲（選んだ期間の全体）")
        assert not button(user, "全体を表示").enabled

        # 31 本のうち、最後の 6 本。3/31 に 2 時間の欠損がある
        zoom_in_browser(user, 25, 30)

        await see(user, "表示中の範囲（拡大中）")
        assert text_of(user, "visible-period").startswith("2030/3/26〜3/31")
        # 142 時間 × 300・500・100・400 Wh
        assert sorted(totals()) == ["売電量 14.20 kWh", "消費量 71.00 kWh", "発電量 42.60 kWh", "買電量 56.80 kWh"]
        await see(user, "142/144時間")
        assert text_of(user, "generation") == "222.60 kWh"
        assert text_of(user, "period") == "2030/3/1〜3/31（31日間）"

        choose(user, "全体を表示")
        await see(user, "表示中の範囲（選んだ期間の全体）")
        await wait_until(lambda: sent_range(user) == (0, 30))


async def test_range_is_sent_only_once_until_period_or_unit_changes() -> None:
    """範囲を送り直すと、ブラウザで拡大した通知がまだ届いていないときに、その拡大を巻き戻す。"""

    async def redraw(item: str) -> None:
        shown = chart_options(user)["legend"]["selected"][item]
        user.find(kind=ui.checkbox, content=item).click()
        await wait_until(lambda: chart_options(user)["legend"]["selected"][item] is not shown)

    async with open_dashboard(february_and_march()) as user:
        assert sent_range(user) == (0, 30)
        # ブラウザで拡大していても、通知が届くまで Python からは分からない
        await redraw("消費")
        assert sent_range(user) is None

        choose(user, "週")
        await wait_until(lambda: sent_range(user) == (0, 4))
        await redraw("消費")
        assert sent_range(user) is None

        choose(user, "前の期間")
        await wait_until(lambda: sent_range(user) == (0, 4) and bar_count(user) == 5)
        await redraw("消費")
        assert sent_range(user) is None


async def test_touched_values_are_hidden_when_chart_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    """残すと、日付と値が別々の棒のものになるか、隠した項目の値が見え続ける。"""
    hide = [
        ("dispatchAction", {"type": "hideTip"}),
        ("dispatchAction", {"type": "updateAxisPointer", "currTrigger": "leave"}),
    ]
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(ui.echart, "run_chart_method", lambda _, *args: calls.append(args))

    async def hides(condition: Callable[[], object]) -> bool:
        await wait_until(condition)
        made = list(calls)
        calls.clear()
        return made == hide

    async with open_dashboard(february_and_march()) as user:
        user.find(kind=ui.checkbox, content="消費").click()
        assert await hides(lambda: chart_options(user)["legend"]["selected"]["消費"] is False)
        user.find(ui.switch).click()
        assert await hides(lambda: chart_options(user)["title"][0]["textStyle"]["color"] == DARK.text)
        choose(user, "週")
        assert await hides(lambda: bar_count(user) == 5)
        choose(user, "数値一覧")
        await see(user, ui.table)
        assert await hides(lambda: calls)


async def test_touched_values_are_kept_when_only_zero_labels_change(monkeypatch: pytest.MonkeyPatch) -> None:
    def has_labels() -> bool:
        return any("label" in bar for bar in chart_options(user)["series"][0]["data"])

    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(ui.echart, "run_chart_method", lambda _, *args: calls.append(args))
    async with open_dashboard(data(steady(days("2030/02/01", "2030/03/31"), generation=0))) as user:
        choose(user, "時間")
        await wait_until(lambda: bar_count(user) == 744 and not has_labels())
        calls.clear()

        zoom_in_browser(user, 100, 199)
        await wait_until(has_labels)
        assert calls == []


def is_open(element: ui.element) -> bool:
    """スマートフォンの画面で、たたむ部品が開いているか。"""
    assert "ses-fold" in element.classes
    return "ses-open" in element.classes


def parents_of(element: ui.element) -> Iterator[ui.element]:
    return element.ancestors(include_self=True)


async def test_display_settings_are_folded_on_phone_until_opened() -> None:
    async with open_dashboard(february_and_march()) as user:
        toggle = button(user, "表示の設定")
        parts = [
            next(part for part in parents_of(target) if "ses-fold" in part.classes)
            for target in (
                button(user, "週"),
                *user.find(kind=ui.checkbox, content="消費").elements,
                *user.find(kind=ui.checkbox, content="7日平均").elements,
                *user.find(ui.label).elements & user.find("× 値なし").elements,
                *user.find(marker="unit-note").elements,
            )
        ]
        assert [is_open(part) for part in parts] == [False] * 5
        assert toggle.props["aria-expanded"] == "false"

        choose(user, "表示の設定")
        assert all(is_open(part) for part in parts)
        assert toggle.props["aria-expanded"] == "true"

        # 期間・グラフと数値一覧の切り替えは、たたまない
        for label in ("1か月", "数値一覧", "全体を表示", "前年同期"):
            assert not any("ses-fold" in part.classes for part in parents_of(button(user, label)))

        choose(user, "表示の設定")
        assert not any(is_open(part) for part in parts)


async def test_omitted_hatching_is_explained_only_on_phone() -> None:
    """PC の画面では、棒が多くても斜線を省かない。"""
    async with open_dashboard(february_and_march()) as user:
        (note,) = user.find(kind=ui.label, content="（棒が多いと省略）").elements - user.find("0 ゼロ").elements

        assert "ses-phone-only" in note.classes
        assert not any("ses-phone-only" in label.classes for label in user.find("一部だけの合計").elements)


async def test_menu_folds_actions_but_never_data_source() -> None:
    async with open_dashboard(february_and_march()) as user:
        (badge,) = user.find(marker="source").elements
        assert not any("ses-fold" in part.classes for part in parents_of(badge))

        menus = [
            next(part for part in parents_of(target) if "ses-fold" in part.classes)
            for target in (button(user, "取り込み"), button(user, "書き出し"), *user.find(ui.switch).elements)
        ]
        assert not is_open(menus[0])
        choose(user, "メニュー")
        assert all(menu is menus[0] and is_open(menu) for menu in menus)

        # 取り込みの画面を閉じた後に、メニューを残さない
        choose(user, "取り込み")
        assert not is_open(menus[0])
        # ボタンがいつも見える PC の画面では、閉じたまま押せる
        choose(user, "取り込み")
        assert not is_open(menus[0])


async def test_choosing_data_source_closes_menu() -> None:
    values = data(steady(days("2030/02/01", "2030/03/31")))
    store = EnergyStore(Path("unused"), {SourceKind.ACTUAL: values, SourceKind.DEMO: values})
    async with open_page(ready(store)) as user:
        await see(user, ui.echart)
        choose(user, "メニュー")
        menu = next(part for part in parents_of(button(user, "架空データ")) if "ses-fold" in part.classes)
        assert is_open(menu)

        choose(user, "架空データ")
        await wait_until(lambda: not is_open(menu))
        await wait_until(lambda: text_of(user, "source") == "架空データを表示中")


async def test_space_for_touched_values_shrinks_with_hidden_items() -> None:
    async with open_dashboard(february_and_march()) as user:
        (chart,) = user.find(ui.echart).elements
        assert chart.parent_slot is not None
        area = chart.parent_slot.parent
        # 期間の 1 行と、6 項目と移動平均 4 本（発電・消費の 7 日と 30 日）を 2 列に並べた 5 行
        assert area.style["--ses-readout-lines"] == "6"

        # 消費と、その移動平均 2 本が減る
        user.find(kind=ui.checkbox, content="消費").click()
        await wait_until(lambda: area.style["--ses-readout-lines"] == "5")


async def test_table_has_short_period_for_narrow_screen() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "数値一覧")
        await see(user, ui.table)
        (table,) = user.find(ui.table).elements

        # どちらを見せるかは CSS で決まるため、両方を渡していることだけを確かめる
        template = table.slots["body-cell-period"].template
        assert template is not None
        assert "{{ props.value }}" in template
        assert "{{ props.row.short_period }}" in template
        assert table.rows[0]["short_period"] == "2030年\n3/1 金"


async def test_zoom_is_kept_when_other_choices_change() -> None:
    async with open_dashboard(february_and_march()) as user:
        zoom_in_browser(user, 25, 30)
        await see(user, "表示中の範囲（拡大中）")

        user.find(kind=ui.checkbox, content="消費").click()
        user.find(kind=ui.checkbox, content="30日平均").click()
        user.find(ui.switch).click()
        choose(user, "前月")
        await see(user, "前月比 ▲ +10.4%（+21.00 kWh）")
        await wait_until(lambda: chart_options(user)["legend"]["selected"]["消費"] is False)
        assert sent_range(user) is None

        choose(user, "数値一覧")
        await see(user, ui.table)
        await wait_until(lambda: len(rows(user)) == 6)
        assert rows(user)[0]["period"] == "2030/3/26（火）"

        user.find(kind=ui.checkbox, content="買電").click()
        choose(user, "グラフ")
        await see(user, ui.echart)
        await wait_until(lambda: chart_options(user)["legend"]["selected"]["買電"] is False)
        assert sent_range(user) is None
        assert text_of(user, "visible-period").startswith("2030/3/26〜3/31")


async def test_zoomed_dates_are_kept_when_unit_changes() -> None:
    async with open_dashboard(february_and_march()) as user:
        # 3/6（水）から 3/12（火）まで
        zoom_in_browser(user, 5, 11)

        choose(user, "時間")
        await wait_until(lambda: sent_range(user) == (5 * 24, 12 * 24 - 1))
        assert text_of(user, "visible-period").startswith("2030/3/6")

        # 週は 2/25、3/4、3/11、3/18、3/25 から始まる
        choose(user, "週")
        await wait_until(lambda: sent_range(user) == (1, 2))
        assert text_of(user, "visible-period").startswith("2030/3/4〜3/17")

        # 週で広がった範囲ではなく、拡大した範囲に戻る
        choose(user, "日")
        await wait_until(lambda: sent_range(user) == (5, 11))
        assert text_of(user, "visible-period").startswith("2030/3/6〜3/12")


@pytest.mark.parametrize(("label", "bars"), [("1か月", 31), ("前の期間", 28), ("1週間", 7)])
async def test_zoom_is_reset_by_choosing_period(label: str, bars: int) -> None:
    async with open_dashboard(february_and_march()) as user:
        zoom_in_browser(user, 15, 30)
        await see(user, "表示中の範囲（拡大中）")

        choose(user, label)

        await see(user, "表示中の範囲（選んだ期間の全体）")
        await wait_until(lambda: sent_range(user) == (0, bars - 1))


async def test_late_or_broken_zoom_notice_is_ignored() -> None:
    async with open_dashboard(february_and_march()) as user:
        old_epoch = chart_options(user)["epoch"]
        choose(user, "1週間")
        await wait_until(lambda: bar_count(user) == 7)

        zoom_in_browser(user, 3, 6, old_epoch)
        for broken in (["x", None], {"start": 0}, None):
            user.find(ui.echart).trigger("chart:datazoom", broken)

        await asyncio.sleep(0.05)
        assert text_of(user, "visible-state") == "表示中の範囲（選んだ期間の全体）"
        assert sent_range(user) == (0, 6)


async def test_zero_labels_are_drawn_only_when_few_bars_are_visible() -> None:
    def has_labels() -> bool:
        return any("label" in bar for bar in chart_options(user)["series"][0]["data"])

    async with open_dashboard(data(steady(days("2030/02/01", "2030/03/31"), generation=0))) as user:
        assert has_labels()
        choose(user, "時間")
        await wait_until(lambda: bar_count(user) == 744 and not has_labels())

        zoom_in_browser(user, 100, 199)
        await wait_until(has_labels)
        # 描き直しても、ブラウザの範囲を巻き戻さない
        assert sent_range(user) is None

        zoom_in_browser(user, 100, 200)
        await wait_until(lambda: not has_labels())


async def test_moving_periods_stops_at_ends_of_data() -> None:
    async with open_dashboard(february_and_march()) as user:
        await see(user, "発電量　2030/3/1〜3/31（31日間）")
        assert not button(user, "次の期間").enabled

        # 無効になる前に続けて届いた操作でも、データの外へ出ない
        back = user.find(kind=ui.button, marker="前の期間")
        back.trigger("click")
        back.trigger("click")
        await see(user, "発電量　2030/2/1〜2/28（28日間）")
        assert not button(user, "前の期間").enabled

        choose(user, "次の期間")
        await see(user, "発電量　2030/3/1〜3/31（31日間）")
        assert not button(user, "次の期間").enabled

        # 選択中の期間をもう一度押すと、最新に戻る
        choose(user, "前の期間")
        await see(user, "発電量　2030/2/1〜2/28（28日間）")
        choose(user, "1か月")
        await see(user, "発電量　2030/3/1〜3/31（31日間）")

        # 別の期間を選ぶと、最新から始める
        choose(user, "前の期間")
        await see(user, "発電量　2030/2/1〜2/28（28日間）")
        choose(user, "1週間")
        await see(user, "発電量　2030/3/25〜3/31（7日間）")

        choose(user, "全期間")
        await see(user, "発電量　2030/2/1〜3/31（59日間）")
        assert not button(user, "前の期間").enabled
        assert not button(user, "次の期間").enabled


async def test_choosing_same_period_while_zoomed_keeps_position() -> None:
    """拡大中は、まず全体に戻すだけにする。見ていた過去の期間から離れない。"""
    async with open_dashboard(february_and_march()) as user:
        choose(user, "前の期間")
        await wait_until(lambda: bar_count(user) == 28)
        zoom_in_browser(user, 0, 9)
        await see(user, "表示中の範囲（拡大中）")

        choose(user, "1か月")

        await see(user, "表示中の範囲（選んだ期間の全体）")
        assert text_of(user, "period") == "2030/2/1〜2/28（28日間）"


async def test_unavailable_units_are_disabled_with_reason() -> None:
    def enabled() -> list[str]:
        return [unit for unit in ("時間", "日", "週", "月", "年") if button(user, unit).enabled]

    async with open_dashboard(february_and_march()) as user:
        assert enabled() == ["時間", "日", "週"]
        note = text_of(user, "unit-note")
        assert "月・年" in note
        assert "期間" in note

        choose(user, "1年")
        await wait_until(lambda: enabled() == ["日", "週", "月"])
        assert is_pressed(user, "週")
        assert "棒が多すぎ" in text_of(user, "unit-note")


async def test_unit_is_remembered_for_each_period() -> None:
    async with open_dashboard(february_and_march()) as user:
        choose(user, "週")
        await wait_until(lambda: bar_count(user) == 5)
        choose(user, "1週間")
        await wait_until(lambda: bar_count(user) == 7)
        assert is_pressed(user, "日")

        choose(user, "1か月")
        await wait_until(lambda: bar_count(user) == 5)
        assert is_pressed(user, "週")


def enter_dates(user: User, first: str, last: str) -> None:
    for label, value in (("開始日", first), ("終了日", last)):
        (box,) = user.find(kind=ui.input, content=label).elements
        box.value = value

    choose(user, "表示")


async def test_custom_period_starts_from_current_and_accepts_dates() -> None:
    async with open_dashboard(february_and_march()) as user:
        await user.should_not_see(ui.input)
        choose(user, "任意")
        await see(user, ui.input)
        assert text_of(user, "period") == "2030/3/1〜3/31（31日間）"

        enter_dates(user, "2030-03-31", "2030-03-31")
        await see(user, "発電量　2030/3/31（1日間）")
        assert bar_count(user) == 24

        # データのない期間は、0 ではなく、データがないと示す
        enter_dates(user, "2031-01-01", "2031-01-02")
        await see(user, "データは 0/48時間（0.0%）")
        assert "kWh" not in text_of(user, "generation")
        assert button(user, "前の期間").enabled
        assert not button(user, "次の期間").enabled


@pytest.mark.parametrize(("first", "last"), [("2030-03-02", "2030-03-01"), ("", "2030-03-01"), ("2030-02-30", "x")])
async def test_unusable_dates_show_reason_and_leave_view_unchanged(first: str, last: str) -> None:
    def errors() -> list[str]:
        labels = user.find(ui.label).elements
        return [label.text for label in labels if label.props.get("role") == "alert"]

    browser = Browser()
    async with open_dashboard(february_and_march(), browser) as user:
        choose(user, "任意")
        await see(user, ui.input)
        assert errors() == []
        saved = browser.saved

        enter_dates(user, first, last)
        await wait_until(errors)
        assert text_of(user, "period") == "2030/3/1〜3/31（31日間）"
        assert browser.saved == saved

        enter_dates(user, "2030-02-01", "2030-02-28")
        await see(user, "発電量　2030/2/1〜2/28（28日間）")
        assert errors() == []

        # 任意期間と同じ日付になる期間へ移っても、理由は残さない
        enter_dates(user, "2030-03-01", "2030-03-31")
        await see(user, "発電量　2030/3/1〜3/31（31日間）")
        enter_dates(user, first, last)
        await wait_until(errors)
        choose(user, "1か月")
        await wait_until(lambda: errors() == [])


async def test_date_inputs_follow_period_without_discarding_typed_dates() -> None:
    def dates() -> dict[str, Any]:
        boxes = user.find(ui.input).elements
        return {str(box.props["label"]): box.value for box in boxes}

    async with open_dashboard(february_and_march()) as user:
        choose(user, "任意")
        await see(user, ui.input)
        assert dates() == {"開始日": "2030-03-01", "終了日": "2030-03-31"}

        # 入力の途中で単位を変えても、消さない
        (first,) = user.find(kind=ui.input, content="開始日").elements
        first.value = "2030-03-10"
        choose(user, "週")
        await wait_until(lambda: bar_count(user) == 5)
        assert dates() == {"開始日": "2030-03-10", "終了日": "2030-03-31"}

        choose(user, "前の期間")
        await see(user, "発電量　2030/2/1〜2/28（28日間）")
        assert dates() == {"開始日": "2030-02-01", "終了日": "2030-02-28"}


async def test_settings_are_restored_after_reopening() -> None:
    browser = Browser()
    async with open_dashboard(february_and_march(), browser) as user:
        choose(user, "任意")
        await see(user, ui.input)
        enter_dates(user, "2030-03-01", "2030-03-31")
        choose(user, "週")
        await wait_until(lambda: bar_count(user) == 5)
        choose(user, "前月")
        user.find(kind=ui.checkbox, content="売電").click()
        user.find(kind=ui.checkbox, content="30日平均").click()
        user.find(ui.switch).click()
        zoom_in_browser(user, 0, 1)
        await see(user, "表示中の範囲（拡大中）")
        # 拡大した範囲と、移動した位置は保存しない
        choose(user, "数値一覧")
        choose(user, "前の期間")
        await see(user, "発電量　2030/2/1〜2/28（28日間）")

    # サーバーの状態は残らず、ブラウザの設定だけで戻す
    async with open_dashboard(february_and_march(), browser) as user:
        await see(user, "発電量　2030/3/1〜3/31（31日間）")
        await see(user, "前月比 ▲ +10.4%（+21.00 kWh）")
        assert all(is_pressed(user, label) for label in ("任意", "週", "前月", "数値一覧"))
        assert text_of(user, "visible-state") == "表示中の範囲（選んだ期間の全体）"
        assert len(rows(user)) == 5
        columns = set(rows(user)[0])
        assert "sell" not in columns
        assert {"generation", "consumption", "buy"} <= columns
        assert {column for column in columns if column.startswith("generation_")} == {"generation_90"}
        (dark,) = user.find(ui.dark_mode).elements
        assert dark.value is True

        # 数値一覧で開いた画面でも、グラフに切り替えられる
        choose(user, "グラフ")
        await see(user, ui.echart)
        assert sent_range(user) == (0, 4)


async def test_broken_settings_open_default_view(caplog: pytest.LogCaptureFixture) -> None:
    broken = Browser(json.dumps({"version": 1, "span": "secret"}))
    async with open_dashboard(february_and_march(), broken) as user:
        await see(user, "発電量　2030/3/1〜3/31（31日間）")
        assert is_pressed(user, "1か月")

    assert "field=span" in caplog.text
    assert "secret" not in caplog.text


async def test_browser_without_answer_opens_default_view(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("solar_energy_studio.gui.browser_storage._TIMEOUT_SECONDS", 0.01)
    async with user_simulation(create_root(ready(demo_store(february_and_march())))) as user:
        await user.open("/")
        await see(user, "発電量　2030/3/1〜3/31（31日間）")

    assert warnings(caplog) == ["settings ignored: reason=timeout"]


async def test_whole_period_missing_is_not_shown_as_zero() -> None:
    values = data(steady(days("2030/03/01", "2030/03/31"), generation=None))
    async with open_dashboard(values) as user:
        await see(user, "欠損")
        await see(user, "データは 0/744時間（0.0%）")
        assert {bar["text"] for bar in chart_options(user)["series"][0]["data"]} == {"欠損"}


@pytest.mark.parametrize("readings", [[], [Reading(day("2030/03/01").start, None, None, None, None)]])
async def test_message_is_shown_without_data(readings: list[Reading]) -> None:
    async with open_page(ready(demo_store(data(readings)))) as user:
        await see(user, "表示できるデータがありません。")
        await user.should_not_see("架空データを表示中")
        await user.should_not_see(ui.echart)


async def test_progress_is_shown_until_data_is_ready() -> None:
    loaded: Future[EnergyStore] = Future()
    loaded.set_running_or_notify_cancel()
    async with open_page(loaded) as user:
        await see(user, "データを準備しています…")
        await see(user, ui.spinner)

        loaded.set_result(demo_store(february_and_march()))

        await see(user, "222.60 kWh")
        await user.should_not_see("データを準備しています…")


async def test_load_failure_before_opening_shows_reason() -> None:
    loaded: Future[EnergyStore] = Future()
    loaded.set_exception(StorageError("データの保存先の空き容量が足りません"))
    async with open_page(loaded) as user:
        await see(user, "データを準備できませんでした。データの保存先の空き容量が足りません。")
        await see(user, "アプリを終了します。")


async def test_load_failure_while_waiting_does_not_leak_details(caplog: pytest.LogCaptureFixture) -> None:
    loaded: Future[EnergyStore] = Future()
    loaded.set_running_or_notify_cancel()
    with caplog.at_level(logging.INFO):
        async with open_page(loaded) as user:
            await see(user, "データを準備しています…")

            loaded.set_exception(OSError("/home/someone/secret.sqlite3"))

            await see(user, "データを準備できませんでした。想定外のエラーが起きました（OSError）。")
            await user.should_not_see("secret")
            # 取り出されなかった例外は、待っていた Future が破棄されるときに asyncio がログに出す
            gc.collect()

    # caplog.text には、traceback も含まれる
    assert "secret" not in caplog.text
    assert "never retrieved" not in caplog.text


@pytest.mark.parametrize("is_connected", [True, False])
async def test_page_deleted_while_waiting_ends_quietly(caplog: pytest.LogCaptureFixture, is_connected: bool) -> None:
    """準備中に閉じた画面や、接続しない要求（curl など）で作られた画面は、片付けられた後に部品へ触れない。"""
    loaded: Future[EnergyStore] = Future()
    loaded.set_running_or_notify_cancel()
    async with open_page(loaded) as user:
        await see(user, "データを準備しています…")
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
        loaded.set_result(demo_store(february_and_march()))
        await asyncio.sleep(0.05)

    assert warnings(caplog) == []


async def test_page_that_never_connects_ends_quietly(caplog: pytest.LogCaptureFixture) -> None:
    """データの準備が済んでいても、接続しない要求（curl など）からは、設定の返事が来ない。"""
    async with open_dashboard(february_and_march()) as user:
        opened = set(Client.instances)
        await user.http_client.get("/")
        (client_id,) = set(Client.instances) - opened

        Client.instances[client_id].delete()
        await asyncio.sleep(0.05)

    assert warnings(caplog) == []


class SlowHours:
    """1 時間ごとの集計だけを、許すまで終わらせない。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.may_finish = threading.Event()
        self.started: list[Unit] = []
        monkeypatch.setattr("solar_energy_studio.gui.dashboard.build_view", self._build_view)

    def _build_view(self, data: EnergyData, period: Period, unit: Unit, base: ComparisonBase | None) -> DashboardView:
        self.started.append(unit)
        if unit is Unit.HOUR:
            assert self.may_finish.wait(timeout=10)

        return build_view(data, period, unit, base)


async def test_slow_result_does_not_overwrite_newer_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    async with open_dashboard(february_and_march()) as user:
        slow = SlowHours(monkeypatch)
        choose(user, "時間")
        await see(user, "集計中…")

        # 待つ間も操作を受け付ける
        choose(user, "週")
        choose(user, "1年")
        await wait_until(lambda: is_pressed(user, "1年"))
        # 画面に残る古い棒を拡大した通知は使わない
        zoom_in_browser(user, 15, 30)
        slow.may_finish.set()

        await wait_until(lambda: bar_count(user) == 53)
        await user.should_not_see("集計中…")
        # 途中の選択（1 か月の週ごと）は作らず、最後の選択だけを作る
        assert slow.started == [Unit.HOUR, Unit.WEEK]
        assert text_of(user, "visible-state") == "表示中の範囲（選んだ期間の全体）"
        assert sent_range(user) == (0, 52)


async def test_page_closed_during_aggregation_ends_quietly(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async with open_dashboard(february_and_march()) as user:
        slow = SlowHours(monkeypatch)
        # 棒が少なく、許せばすぐに集計が終わる期間
        choose(user, "1日")
        await see(user, "集計中…")
        client = user.client
        assert client is not None

        client.delete()
        slow.may_finish.set()
        await asyncio.sleep(0.3)

    assert warnings(caplog) == []


async def test_unexpected_error_is_notified_and_next_choice_works(monkeypatch: pytest.MonkeyPatch) -> None:
    async with open_dashboard(february_and_march()) as user:
        with monkeypatch.context() as broken:
            broken.setattr("solar_energy_studio.gui.dashboard.build_view", lambda *_: 1 / 0)
            choose(user, "1週間")

            await wait_until(lambda: user.notify.contains("処理に失敗しました。画面を読み込み直してください。"))

        choose(user, "1日")
        await wait_until(lambda: bar_count(user) == 24)
