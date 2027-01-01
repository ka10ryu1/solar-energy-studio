"""取り込みと書き出しの画面のテスト。ブラウザは使わない。値はすべて架空。"""

import asyncio
import gc
import logging
import threading
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from analytics_helpers import days
from csv_helpers import manufacturer_file
from gui_helpers import steady
from nicegui import ui
from nicegui.testing import User, UserInteraction
from page_helpers import (
    Browser,
    button,
    button_texts,
    chart_options,
    choose,
    is_pressed,
    open_page,
    ready,
    see,
    text_of,
    wait_until,
    warnings,
    zoom_in_browser,
)
from storage_helpers import Row, import_data, jst, reading, to_rows

from solar_energy_studio.config import MAX_IMPORT_BYTES
from solar_energy_studio.csv_files.reader import read_csv
from solar_energy_studio.csv_files.standard import write_readings
from solar_energy_studio.gui.import_dialog import parse_modified_time
from solar_energy_studio.models import SourceKind
from solar_energy_studio.storage.database import open_database
from solar_energy_studio.storage.imports import ImportData, save_import
from solar_energy_studio.storage.readings import list_imports
from solar_energy_studio.store import EnergyStore, load_data

ACTUAL, DEMO = SourceKind.ACTUAL, SourceKind.DEMO
NOW = jst("2030/04/01 12:00")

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


@pytest.fixture
def path(tmp_path: Path) -> Path:
    """毎時 300 Wh 発電する 2030 年 3 月の架空データが入った DB。"""
    path = tmp_path / "test.sqlite3"
    with open_database(path) as conn:
        save_import(conn, ImportData(DEMO, 60, "demo", tuple(steady(days("2030/03/01", "2030/03/31")))))

    return path


@pytest.fixture
def store(path: Path) -> EnergyStore:
    with open_database(path) as conn:
        return EnergyStore(path, {kind: load_data(conn, kind) for kind in SourceKind})


@asynccontextmanager
async def open_screen(store: EnergyStore) -> AsyncGenerator[User]:
    async with open_page(ready(store)) as user:
        await see(user, "表示中の範囲（選んだ期間の全体）")
        yield user


def file_of(*rows: Row, kind: SourceKind = ACTUAL) -> bytes:
    return write_readings(kind, 60, [reading(row) for row in rows])


async def upload(user: User, content: bytes, *, name: str = "架空.csv", modified_at: datetime | None = None) -> None:
    """ブラウザでファイルを選んだときと同じ順に、更新日時の通知と、ファイルの中身を送る。"""
    choose(user, "取り込み")
    await see(user, ui.upload)
    (target,) = user.find(ui.upload).elements
    now_ms = int(datetime.now(NOW.tzinfo).timestamp() * 1000)
    modified_ms = now_ms if modified_at is None else int(modified_at.timestamp() * 1000)
    user.find(ui.upload).trigger("added", [modified_ms, now_ms])
    await target.handle_uploads([ui.upload.SmallFileUpload(name, "text/csv", content)])


def fact(user: User, name: str) -> str:
    (label,) = user.find(kind=ui.label, marker=name).elements
    return str(label.text)


def notes(user: User, marker: str) -> set[str]:
    return {str(label.text) for label in user.find(kind=ui.label, marker=marker).elements}


def import_count(path: Path, kind: SourceKind) -> int:
    with open_database(path) as conn:
        return len(list_imports(conn, kind))


FIRST: Row = ("2024/01/01 10:00", 3000, 500, 1000, 0)
SECOND: Row = ("2024/01/01 11:00", None, 600, 2600, 0)
CHANGED: Row = ("2024/01/01 10:00", 3100, 600, 1000, 0)


async def test_file_is_confirmed_then_saved_and_shown(store: EnergyStore, path: Path) -> None:
    async with open_screen(store) as user:
        await see(user, "架空データを表示中")
        assert "実データ" not in button_texts(user)

        await upload(user, file_of(FIRST, SECOND), modified_at=jst("2024/02/03 04:05"))

        await see(user, "計測値の行")
        assert [fact(user, name) for name in ("取り込み先", "ファイル", "更新日時", "期間", "計測値の行")] == [
            "実データ",
            "架空.csv",
            "2024/02/03 04:05",
            "2024/1/1 10:00〜12:00",
            "2 行（60 分ごと）",
        ]
        assert fact(user, "加わる行") == "2 行"
        assert fact(user, "取り込み済みと重なる行") == "0 行"
        assert fact(user, "変わる値") == "0 件"
        # 確認するまで、DB を変えない
        assert import_count(path, ACTUAL) == 0

        choose(user, "取り込む")

        await see(user, "取り込みました。")
        assert fact(user, "加わった行") == "2 行"
        await see(user, "実データを表示中")
        await user.should_not_see("架空データを表示中")
        # 発電は 1 区間だけ。架空データと合算しない
        await see(user, "3.00 kWh")
        assert to_rows(store.read_all(ACTUAL)) == [FIRST, SECOND]

        choose(user, "閉じる")
        choose(user, "架空データ")
        await see(user, "架空データを表示中")
        # 744 時間 × 300 Wh
        await see(user, "223.20 kWh")

    # 開き直すと、実データを表示する
    async with open_screen(store) as user:
        await see(user, "実データを表示中")


async def test_manufacturer_file_is_shown_as_actual_data_with_estimates(store: EnergyStore) -> None:
    content = manufacturer_file(
        "2024/01/01 10:00,3.00,0.50,1.00,0.00",
        "2024/01/01 11:00,3.20,0.60,2.60,0.00",
        "2024/01/01 20:00,0.00,0.80,0.00,0.10",
    )
    async with open_screen(store) as user:
        await upload(user, content, modified_at=jst("2024/02/03 04:05"))
        await see(user, "取り込む")
        assert [fact(user, name) for name in ("取り込み先", "期間", "計測値の行")] == [
            "実データ",
            "2024/1/1 10:00〜21:00",
            "3 行（60 分ごと）",
        ]
        await user.should_not_see(kind=ui.label, marker="caution")

        choose(user, "取り込む")

        await see(user, "実データを表示中")
        choose(user, "閉じる")
        choose(user, "1日")
        await wait_until(lambda: len(chart_options(user)["xAxis"][0]["data"]) == 24)
        option = chart_options(user)
        texts = {series["name"]: [bar.get("text") for bar in series["data"]] for series in option["series"]}
        # 10:00 は 1.50 kWh の充電、11:00 は 0、20:00 は 0.70 kWh の放電
        assert [texts["充電（推計）"][hour] for hour in (10, 11, 20)] == ["1.50 kWh", "0 kWh", "0 kWh"]
        assert [texts["放電（推計）"][hour] for hour in (10, 11, 20)] == ["0 kWh", "0 kWh", "0.70 kWh"]
        assert option["title"][2]["text"] == "充電 ↑・放電 ↓（kWh、推計）"


async def test_changed_manufacturer_header_is_explained(store: EnergyStore, path: Path) -> None:
    async with open_screen(store) as user:
        await upload(user, manufacturer_file(header="データ日時,発電量(kwh),消費量(kwh),売電量(kwh)"))

        await see(user, "取り込めませんでした。保存済みのデータは変わっていません。")
        (reason,) = notes(user, "problem")
        assert reason.startswith("見出しに、必要な列がありません：買電量(kwh)")
        assert import_count(path, ACTUAL) == 0


async def test_cancel_saves_nothing(store: EnergyStore, path: Path) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST))
        await see(user, "取り込む")

        choose(user, "中止")

        await user.should_not_see("中止")
        await see(user, "架空データを表示中")
        assert import_count(path, ACTUAL) == 0


async def test_cautions_and_counts_are_shown_before_saving(store: EnergyStore, path: Path) -> None:
    with open_database(path) as conn:
        save_import(conn, replace(import_data(FIRST, SECOND), file_sha256="0" * 64, file_modified_at=NOW))

    older = file_of(("2024/01/01 10:00", 3100, 600, None, 0), ("2024/01/01 11:00", 700, 600, 2600, 0))
    async with open_screen(store) as user:
        await upload(user, older.removesuffix(b"\r\n"), modified_at=jst("2024/02/03 04:05"))

        await see(user, "取り込む")
        names = ("加わる行", "取り込み済みと重なる行", "変わる値", "欠損が埋まる値", "空欄のため残す値")
        assert [fact(user, name) for name in names] == ["0 行", "2 行", "2 件", "1 件", "1 件"]
        first, second = sorted(notes(user, "caution"))
        assert first.startswith("ファイルの最後に改行がありません。")
        assert second == (
            "取り込み済みのファイルより、更新日時が古いファイルです。"
            "取り込み済みの値が 2 件変わります。古い値に戻る可能性があります。"
        )


async def test_unknown_time_is_shown_and_can_be_saved(store: EnergyStore, path: Path) -> None:
    async with open_screen(store) as user:
        # 更新日時が分からないと、ブラウザは今の日時を返す
        await upload(user, file_of(("2030/03/01 10:00", 1, 1, 1, 1), kind=DEMO))

        await see(user, "取り込む")
        assert fact(user, "取り込み先") == "架空データ"
        assert fact(user, "更新日時") == "不明（取り込み済みのデータより新しいかを確認できません）"
        assert notes(user, "caution") == {
            "このファイルの更新日時が分からず、取り込み済みの値より新しいかを確認できません。"
            "取り込み済みの値が 4 件変わります。"
        }
        choose(user, "取り込む")
        await see(user, "取り込みました。")
        assert fact(user, "変わった値") == "4 件"
        # 同じ期間のままでも、サマリーとグラフを新しい値にする。743 時間 × 300 Wh + 1 Wh
        await wait_until(lambda: text_of(user, "generation") == "222.90 kWh")
        (chart,) = user.find(ui.echart).elements
        assert chart.options["series"][0]["data"][0]["text"] == "6.90 kWh"

    with open_database(path) as conn:
        assert list_imports(conn, DEMO)[-1].file_modified_at is None


async def test_unknown_time_of_imported_file_is_told_apart(store: EnergyStore) -> None:
    # 架空データは、毎時 300 Wh の発電のほかも 0 ではないため、4 件変わる
    changed = file_of(("2030/03/01 10:00", 1, 1, 1, 1), kind=DEMO)
    async with open_screen(store) as user:
        # アプリが作った架空データの値を変えるだけなら、新しさの注意は出さない
        await upload(user, changed, modified_at=jst("2024/02/03 04:05"))
        await see(user, "取り込む")
        assert fact(user, "変わる値") == "4 件"
        await user.should_not_see(kind=ui.label, marker="caution")
        choose(user, "中止")

        await upload(user, file_of(("2030/04/01 10:00", 1, 1, 1, 1), kind=DEMO))
        await see(user, "取り込む")
        choose(user, "取り込む")
        await see(user, "取り込みました。")
        choose(user, "閉じる")

        await upload(user, changed, modified_at=jst("2024/02/03 04:05"))
        await see(user, "取り込む")
        assert fact(user, "更新日時") == "2024/02/03 04:05"
        assert notes(user, "caution") == {
            "取り込み済みのファイルに、更新日時の分からないものがあり、"
            "取り込み済みの値より新しいかを確認できません。取り込み済みの値が 4 件変わります。"
        }


async def test_problems_are_listed_and_another_file_can_be_chosen(store: EnergyStore, path: Path) -> None:
    broken = file_of(FIRST, SECOND).replace(b"0.60", "秘密".encode())
    async with open_screen(store) as user:
        await upload(user, broken)

        await see(user, "取り込めませんでした。保存済みのデータは変わっていません。")
        assert notes(user, "problem") == {
            "3 行目　消費量(kWh)：数値として読み取れません（使えるのは、半角の数字と小数点だけです）"
        }
        assert "取り込む" not in button_texts(user)
        choose(user, "別のファイルを選ぶ")
        await see(user, ui.upload)
        assert import_count(path, ACTUAL) == 0


async def test_long_problem_list_shows_total(store: EnergyStore) -> None:
    rows = [f"実データ,2024/01/{day:02} 10:00,60,-1,-1,," for day in range(1, 31)]
    header = file_of().decode()
    async with open_screen(store) as user:
        await upload(user, "\n".join([header.strip(), *rows, ""]).encode())

        await see(user, "誤りが 60 件あります。そのうち、先頭の 20 件を表示します。")
        assert len(notes(user, "problem")) == 20


async def test_failed_upload_is_shown(store: EnergyStore, caplog: pytest.LogCaptureFixture) -> None:
    async with open_screen(store) as user:
        choose(user, "取り込み")
        await see(user, ui.upload)

        user.find(ui.upload).trigger("failed")

        await see(user, "ファイルを受け取れませんでした。もう一度選んでください")

    assert warnings(caplog) == ["upload failed"]


async def test_same_file_is_reported(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        for _ in range(2):
            await upload(user, file_of(FIRST))
            await see(user, "取り込む")
            choose(user, "取り込む")
            await see(user, "取り込みました。")
            choose(user, "閉じる")

        await upload(user, file_of(FIRST))
        await see(user, "取り込む")
        # 値が変わらなければ、新しさの注意は出さない
        assert notes(user, "caution") == {"同じ内容のファイルを、すでに取り込んでいます。"}


async def test_same_file_tells_that_later_changes_are_reverted(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        for content, modified_at in ((file_of(FIRST), "2024/02/02 00:00"), (file_of(CHANGED), "2024/02/01 00:00")):
            await upload(user, content, modified_at=jst(modified_at))
            await see(user, "取り込む")
            choose(user, "取り込む")
            await see(user, "取り込みました。")
            choose(user, "閉じる")

        # 更新日時は最も新しいが、値は前の取り込みのものに戻る
        await upload(user, file_of(FIRST), modified_at=jst("2024/02/02 00:00"))
        await see(user, "取り込む")
        assert notes(user, "caution") == {
            "同じ内容のファイルを、すでに取り込んでいます。その後に変わった値 2 件が、このファイルの値に戻ります。"
        }


async def test_importing_screen_shows_latest_period_of_imported_source(store: EnergyStore, path: Path) -> None:
    with open_database(path) as conn:
        save_import(conn, import_data(FIRST))
        store = EnergyStore(path, {kind: load_data(conn, kind) for kind in SourceKind})

    async with open_screen(store) as user:
        await see(user, "実データを表示中")
        choose(user, "架空データ")
        await see(user, "架空データを表示中")
        choose(user, "1週間")
        await see(user, "発電量　2030/3/25〜3/31（7日間）")
        choose(user, "前の期間")
        await see(user, "発電量　2030/3/18〜3/24（7日間）")
        choose(user, "実データ")
        await see(user, "発電量　2023/12/26〜2024/1/1（7日間）")

        await upload(user, file_of(("2030/04/01 10:00", 1, 1, 1, 1), kind=DEMO))
        await see(user, "取り込む")
        choose(user, "取り込む")

        await see(user, "発電量　2030/3/26〜4/1（7日間）")
        assert text_of(user, "source") == "架空データを表示中"


async def test_file_of_blanks_does_not_change_screen(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(("2024/01/01 10:00", None, None, None, None)))
        await see(user, "取り込む")
        choose(user, "取り込む")

        await see(user, "すべての値が空欄のため、グラフに表示できるデータはありません。")
        assert text_of(user, "source") == "架空データを表示中"
        await see(user, "223.20 kWh")


async def test_file_that_arrives_after_closing_is_ignored(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        choose(user, "取り込み")
        await see(user, ui.upload)
        (target,) = user.find(ui.upload).elements
        choose(user, "閉じる")
        choose(user, "取り込み")

        await target.handle_uploads([ui.upload.SmallFileUpload("架空.csv", "text/csv", file_of(FIRST))])

        await asyncio.sleep(0.1)
        await user.should_not_see("計測値の行")


async def test_too_large_file_is_rejected(store: EnergyStore, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "solar_energy_studio")
    async with open_screen(store) as user:
        await upload(user, b"x" * (MAX_IMPORT_BYTES + 1))

        await see(user, "ファイルが大きすぎます。取り込めるのは 20 MB までです")

    assert "import rejected: action=check error=file_too_large" in caplog.messages


async def test_different_interval_is_rejected(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        await upload(user, write_readings(DEMO, 30, [reading(FIRST)]))

        await see(user, "区間の長さが、取り込み済みのデータと違います")


async def test_pressing_twice_saves_once(store: EnergyStore, path: Path) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST))
        await see(user, "取り込む")
        pressing = UserInteraction(user, {button(user, "取り込む")}, None)

        pressing.click().click().click()

        await see(user, "取り込みました。")
        assert fact(user, "加わった行") == "1 行"
        await see(user, "実データを表示中")
        assert import_count(path, ACTUAL) == 1


async def test_change_after_confirmation_must_be_confirmed_again(store: EnergyStore, path: Path) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST), modified_at=jst("2024/02/03 04:05"))
        await see(user, "取り込む")
        assert fact(user, "変わる値") == "0 件"
        with open_database(path) as conn:
            save_import(conn, import_data(("2024/01/01 10:00", 1, 500, 1000, 0)))

        choose(user, "取り込む")

        await see(
            user,
            "確認している間に、保存済みのデータが変わりました。まだ取り込んでいません。もう一度確かめてください。",
        )
        assert fact(user, "変わる値") == "1 件"
        assert import_count(path, ACTUAL) == 1
        choose(user, "取り込む")
        await see(user, "取り込みました。")
        assert fact(user, "変わった値") == "1 件"


async def test_failed_save_keeps_data_and_screen(
    store: EnergyStore, path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST), name="秘密.csv")
        await see(user, "取り込む")
        with open_database(path) as conn:
            conn.execute("CREATE TRIGGER stop BEFORE INSERT ON imports BEGIN SELECT RAISE(ABORT, 'x'); END")

        with caplog.at_level(logging.INFO):
            choose(user, "取り込む")
            await see(user, "取り込めませんでした。保存済みのデータは変わっていません。")

        assert notes(user, "problem") == {
            "DB を読み書きできませんでした。ほかの処理が使用中か、保存先に問題がある可能性があります"
        }
        await see(user, "架空データを表示中")
        await see(user, "223.20 kWh")

    assert warnings(caplog) == ["import failed: action=save error=SQLITE_CONSTRAINT_TRIGGER"]
    assert "秘密" not in caplog.text
    assert str(path.parent) not in caplog.text


async def test_failure_to_reload_does_not_say_that_nothing_was_saved(
    store: EnergyStore, path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST))
        await see(user, "取り込む")
        monkeypatch.setattr("solar_energy_studio.store.load_data", lambda *_: 1 / 0)
        choose(user, "取り込む")

        await see(user, "取り込みは保存しましたが、画面に反映できませんでした。")
        assert notes(user, "problem") == {"アプリを起動し直してください"}
        await user.should_not_see("保存済みのデータは変わっていません")
        assert import_count(path, ACTUAL) == 1

    assert warnings(caplog) == ["import failed: action=reload error=ZeroDivisionError"]


async def test_failed_check_is_logged(store: EnergyStore, path: Path, caplog: pytest.LogCaptureFixture) -> None:
    async with open_screen(store) as user:
        path.write_text("SQLite のファイルではない", encoding="utf-8")
        await upload(user, file_of(FIRST), name="秘密.csv")

        await see(user, "取り込めませんでした。保存済みのデータは変わっていません。")

    assert warnings(caplog) == ["import failed: action=check error=SQLITE_NOTADB"]
    assert "秘密" not in caplog.text
    assert str(path.parent) not in caplog.text


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (file_of(FIRST, SECOND).replace(b"0.60", "秘密".encode()), "import rejected: action=check problems=1"),
        (write_readings(DEMO, 30, [reading(FIRST)]), "import rejected: action=check error=InvalidDataError"),
    ],
)
async def test_rejected_file_is_logged_without_contents(
    store: EnergyStore, caplog: pytest.LogCaptureFixture, content: bytes, message: str
) -> None:
    caplog.set_level(logging.INFO, "solar_energy_studio")
    async with open_screen(store) as user:
        await upload(user, content)
        await see(user, "取り込めませんでした。保存済みのデータは変わっていません。")

    assert message in caplog.messages
    assert not warnings(caplog)
    assert "秘密" not in caplog.text


async def test_unexpected_error_ends_progress_without_details(
    store: EnergyStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError("/home/someone/secret")

    monkeypatch.setattr("solar_energy_studio.gui.import_dialog.check_file", fail)
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST))

        await see(user, "想定外のエラーが起きました（OSError）")
        await user.should_not_see("secret")
        await user.should_not_see("内容を確認しています…")


async def test_progress_is_shown_while_checking_and_saving(
    store: EnergyStore, path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    may_finish = threading.Event()

    def wait_before(name: str) -> None:
        original = getattr(EnergyStore, name)

        def slow(*args: Any) -> Any:
            assert may_finish.wait(timeout=10)
            return original(*args)

        monkeypatch.setattr(EnergyStore, name, slow)

    wait_before("review")
    wait_before("save")
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST))
        await see(user, "内容を確認しています…")
        may_finish.set()
        await see(user, "取り込む")

        may_finish.clear()
        choose(user, "取り込む")
        await see(user, "保存しています…")
        # 待つ間も、ほかの操作を受け付ける
        choose(user, "1日")
        await see(user, "発電量　2030/3/31（1日間）")
        client = user.client
        assert client is not None

        # 保存の途中で画面を閉じても、保存は終わり、集計元に反映される
        client.delete()
        may_finish.set()
        await wait_until(lambda: ACTUAL in store.sources)
        await asyncio.sleep(0.05)

    assert import_count(path, ACTUAL) == 1


async def test_other_screens_show_new_data_but_keep_chosen_source(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        await upload(user, file_of(FIRST))
        await see(user, "取り込む")
        # 片方は計測元を選ばず、もう片方は架空データを選んだ画面
        others = [User(user.http_client) for _ in range(2)]
        for other in others:
            Browser().attach(other)
            await other.open("/")
            await see(other, "架空データを表示中")
            choose(other, "1日")
            await see(other, "発電量　2030/3/31（1日間）")

        choose(user, "取り込む")
        for screen in (user, *others):
            await see(screen, "実データを表示中")
            await see(screen, "3.00 kWh")

        choose(others[1], "架空データ")
        await see(others[1], "7.20 kWh")
        choose(user, "閉じる")
        await upload(user, file_of(("2024/01/01 11:00", 500, 0, 0, 0)))
        await see(user, "取り込む")
        choose(user, "取り込む")

        for screen in (user, others[0]):
            await see(screen, "3.50 kWh")

        assert text_of(others[1], "source") == "架空データを表示中"
        assert is_pressed(others[0], "1日")


async def test_import_without_changes_keeps_position_and_zoom(store: EnergyStore, path: Path) -> None:
    same = file_of(("2030/03/01 10:00", 300, 500, 100, 400), kind=DEMO)
    async with open_screen(store) as user:
        other = User(user.http_client)
        Browser().attach(other)
        await other.open("/")
        await see(other, "表示中の範囲（選んだ期間の全体）")
        for screen in (user, other):
            choose(screen, "1週間")
            await see(screen, "発電量　2030/3/25〜3/31（7日間）")
            choose(screen, "前の期間")
            await see(screen, "発電量　2030/3/18〜3/24（7日間）")
            zoom_in_browser(screen, 0, 2)
            await see(screen, "表示中の範囲（拡大中）")

        await upload(user, same)
        await see(user, "取り込む")
        choose(user, "取り込む")
        await see(user, "取り込みました。")
        await asyncio.sleep(0.2)

        for screen in (user, other):
            await see(screen, "発電量　2030/3/18〜3/24（7日間）")
            await see(screen, "表示中の範囲（拡大中）")

        assert import_count(path, DEMO) == 2

        # ほかの計測元を表示していれば、中身が変わらなくても、取り込んだ計測元に切り替える
        choose(user, "閉じる")
        for content in (file_of(FIRST), same):
            await upload(user, content)
            await see(user, "取り込む")
            choose(user, "取り込む")
            await see(user, "取り込みました。")
            choose(user, "閉じる")

        await see(user, "架空データを表示中")
        await see(user, "発電量　2030/3/25〜3/31（7日間）")
        await see(other, "実データを表示中")


async def test_exports_can_be_downloaded(store: EnergyStore) -> None:
    async with open_screen(store) as user:
        choose(user, "書き出し")
        user.find(marker="export-readings").click()
        response = await user.download.next(timeout=10)
        content = read_csv(response.content)
        assert (content.source_kind, len(content.readings)) == (DEMO, 744)

        choose(user, "1週間")
        await see(user, "発電量　2030/3/25〜3/31（7日間）")
        user.find(marker="export-totals").click()
        response = await user.download.next(timeout=10)
        lines = response.content.decode("utf-8-sig").splitlines()
        assert [line.split(",")[2] for line in lines[1:]] == [f"2030/03/{day} 00:00" for day in range(25, 32)]


async def test_failed_export_is_notified(store: EnergyStore, path: Path, caplog: pytest.LogCaptureFixture) -> None:
    async with open_screen(store) as user:
        path.write_text("SQLite のファイルではない", encoding="utf-8")
        choose(user, "書き出し")
        user.find(marker="export-readings").click()

        await wait_until(lambda: user.notify.contains("書き出せませんでした。DB が壊れているか"))

    assert warnings(caplog) == ["export failed: error=SQLITE_NOTADB"]


@pytest.mark.parametrize(
    ("modified", "expected"),
    [
        (jst("2030/03/31 10:00"), jst("2030/03/31 10:00")),
        (NOW - timedelta(seconds=5), NOW - timedelta(seconds=5)),
        # 選ぶ直前に更新されたように見えるファイルは、日時が分からないものと区別できない
        (NOW - timedelta(seconds=4.999), None),
        (NOW, None),
        (jst("2000/01/01 00:00"), jst("2000/01/01 00:00")),
        (jst("1999/12/31 23:59"), None),
    ],
)
def test_modified_time_is_checked(modified: datetime, expected: datetime | None) -> None:
    args = [int(modified.timestamp() * 1000), int(NOW.timestamp() * 1000)]

    assert parse_modified_time(args, NOW) == expected


def test_modified_time_is_cut_to_seconds() -> None:
    base = int(jst("2030/03/31 10:00").timestamp() * 1000)

    assert parse_modified_time([base + 999, base + 100_000], NOW) == jst("2030/03/31 10:00")


@pytest.mark.parametrize(
    "args",
    [
        None,
        [],
        {},
        "x",
        [1],
        [None, 1893500000000],
        ["1893400000000", 1893500000000],
        [1893400000000.5, 1893500000000],
        [-1, 1893500000000],
        # ブラウザの時計が未来で、更新日時もサーバーの今より後
        [4000000000000, 4100000000000],
        [10**30, 10**31],
    ],
)
def test_strange_modified_time_is_unknown(args: object) -> None:
    assert parse_modified_time(args, NOW) is None
