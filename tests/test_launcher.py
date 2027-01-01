"""起動に伴う確認のテスト。アプリと、ポートを使っている別のアプリを、実際に動かして確かめる。"""

import http.client
import json
import socket
import sqlite3
import time
import webbrowser
from collections.abc import Generator, Iterator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from server_helpers import HANDSHAKE, SOCKET_IO, RunningApp, free_port, run_app

from solar_energy_studio import __main__ as app
from solar_energy_studio import launcher
from solar_energy_studio.models import SourceKind
from solar_energy_studio.storage.database import open_database
from solar_energy_studio.store import load_data

OWN_STATUS = b'{"app":"solar-energy-studio"}'
# 画面との接続を閉じないと、ポーリングでは 8 分待つ。CI の遅さを見込んだ上限
STOP_LIMIT_SECONDS = 10
# ブラウザを開く代わりに、開く時点でアドレスに接続できることを確かめ、端末に書く
PRINT_OPENED = """
import urllib.request, webbrowser
def open_url(url):
    print("opened:", url, urllib.request.urlopen(url).status, flush=True)
    return True
webbrowser.open = open_url
"""


@pytest.fixture(scope="module")
def running_app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningApp]:
    with run_app(tmp_path_factory.mktemp("running")) as started:
        yield started


class Launch:
    """このテストのプロセスでの起動。画面のサーバーとブラウザは、実際には動かさず、記録だけをする。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.server_ports: list[int] = []
        self.opened_urls: list[str] = []
        self._monkeypatch = monkeypatch

    def __call__(self, port: int, *arguments: str) -> int:
        """ポートを指定して起動し、終了コードを返す。"""
        self._monkeypatch.setenv("SES_PORT", str(port))
        return app.main(arguments)

    def open_url(self, url: str) -> bool:
        self.opened_urls.append(url)
        return True


@pytest.fixture
def launch(isolated_main: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Launch:
    record = Launch(monkeypatch, tmp_path / "data")
    monkeypatch.setattr("nicegui.ui.run", lambda *_, **options: record.server_ports.append(options["port"]))
    monkeypatch.setattr(webbrowser, "open", record.open_url)
    return record


@contextmanager
def serving(body: bytes, status: int = 200, port: int = 0) -> Generator[int]:
    """どの要求にも同じ応答を返すサーバーを動かし、そのポート番号を渡す。"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def connect(port: int, transport: str) -> http.client.HTTPConnection:
    """ブラウザが画面を開いている間の接続を作る。"""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    if transport == "websocket":
        connection.request("GET", SOCKET_IO + "websocket", headers=HANDSHAKE)
        assert connection.getresponse().status == 101
        return connection

    connection.request("GET", SOCKET_IO + "polling")
    session = json.loads(connection.getresponse().read()[1:])["sid"]
    # 送るものができるまで、サーバーは応答を待たせる
    connection.request("GET", f"{SOCKET_IO}polling&sid={session}")
    return connection


@pytest.mark.parametrize("transport", ["polling", "websocket"])
# 20 回は、止まり終わるまで押し続けた場合
@pytest.mark.parametrize("times", [1, 2, 20])
def test_interrupt_stops_server_while_page_is_open(tmp_path: Path, transport: str, times: int) -> None:
    with run_app(tmp_path) as started:
        connection = connect(started.port, transport)
        # 応答を待たせる要求が、サーバーに届くのを待つ
        time.sleep(0.5)

        started.interrupt(times)

        assert started.process.wait(STOP_LIMIT_SECONDS) == 0
        connection.close()
        assert "停止しました。" in started.log
        for detail in ("Traceback", "ERROR"):
            assert detail not in started.log


@pytest.mark.parametrize("succeeds", [True, False])
def test_interrupt_waits_for_first_loading(tmp_path: Path, succeeds: bool) -> None:
    """初めての起動で、架空データを用意している途中に止めても、最後まで終わらせ、失敗したら理由を示す。"""
    setup = f"""
from solar_energy_studio import loading
from solar_energy_studio.storage.database import StorageError
import time
generate = loading.generate_readings
def generate_late(last_day):
    print("generating", flush=True)
    while not Path({str(tmp_path / "released")!r}).exists():
        time.sleep(0.01)

    if not {succeeds}:
        raise StorageError("架空データを保存できません")

    return generate(last_day)
loading.generate_readings = generate_late
"""
    with run_app(tmp_path, setup=setup) as started:
        started.wait_for("generating")
        started.interrupt()
        deadline = time.monotonic() + 30
        while not launcher.is_port_free(started.port):
            assert time.monotonic() < deadline, started.log
            time.sleep(0.05)

        # サーバーが止まり切って、読み込みだけを待っている間にも届くよう、1 秒ほど押し続ける
        started.interrupt(20)
        assert started.process.poll() is None
        (tmp_path / "released").touch()

        assert started.process.wait(30) == (0 if succeeds else 1)
        assert ("架空データを保存できません" in started.log) is not succeeds
        assert ("停止しました。" in started.log) is succeeds
        assert "Traceback" not in started.log

    with open_database(tmp_path / "data" / "solar-energy.sqlite3") as conn:
        assert (load_data(conn, SourceKind.DEMO) is not None) is succeeds


@pytest.mark.parametrize("succeeds", [True, False])
def test_interrupt_waits_for_result_of_import(tmp_path: Path, succeeds: bool) -> None:
    """取り込みの保存中に止めても、保存を頼んだ画面の処理が、成功か失敗かを受け取れる。"""
    # 取り込みの画面と同じように、別のスレッドで保存する。テストが DB をロックしてから始める
    setup = f"""
import asyncio
from datetime import datetime
import nicegui
from solar_energy_studio.models import JST, Reading, SourceKind
from solar_energy_studio.storage.database import StorageError
from solar_energy_studio.storage.imports import ImportData
start = app.start_loading
def start_and_save(*arguments):
    loaded = start(*arguments)
    async def save():
        store = await asyncio.wrap_future(loaded)
        data = ImportData(SourceKind.ACTUAL, 60, "test", (Reading(datetime(2024, 1, 1, tzinfo=JST), 100, 100, 0, 0),))
        review = store.review(data)
        print("reviewed", flush=True)
        while not Path({str(tmp_path / "locked")!r}).exists():
            await asyncio.sleep(0.01)

        saving = asyncio.create_task(asyncio.to_thread(store.save, data, review))
        while not store.is_saving:
            await asyncio.sleep(0.01)

        print("saving", flush=True)
        try:
            await saving
        except StorageError:
            print("result: failed", flush=True)
        else:
            print("result: saved", flush=True)

    nicegui.app.on_startup(save)
    return loaded

app.start_loading = start_and_save
"""
    path = tmp_path / "data" / "solar-energy.sqlite3"
    with run_app(tmp_path, setup=setup) as started:
        started.wait_for("reviewed")
        with closing(sqlite3.connect(path, autocommit=True)) as other:
            other.execute("BEGIN IMMEDIATE")
            (tmp_path / "locked").touch()
            started.wait_for("saving")
            started.interrupt(2)
            started.wait_for("保存が終わるのを待ってから止めます")
            if succeeds:
                other.execute("ROLLBACK")

            # ロックされたままなら、SQLite が 5 秒待ってから失敗する
            assert started.process.wait(30) == 0

        assert f"result: {'saved' if succeeds else 'failed'}" in started.log
        assert "Traceback" not in started.log

    with open_database(path) as conn:
        assert (load_data(conn, SourceKind.ACTUAL) is not None) is succeeds


@pytest.mark.parametrize("arguments", [[], ["--open-browser"]])
def test_second_launch_shows_running_page(
    launch: Launch, running_app: RunningApp, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    url = f"http://127.0.0.1:{running_app.port}/"

    assert launch(running_app.port, *arguments) == 0

    assert f"すでに起動しています。起動中の画面は {url} で開けます" in capsys.readouterr().out
    assert launch.opened_urls == ([url] if arguments else [])
    assert launch.server_ports == []
    # 起動しないほうは、DB にも触れない
    assert not launch.data_dir.exists()


@pytest.mark.parametrize(
    ("body", "status"),
    [
        pytest.param(b"<title>Solar Energy Studio</title>", 200, id="other page"),
        pytest.param(b'{"app":"other"}', 200, id="other name"),
        pytest.param(OWN_STATUS + b" ", 200, id="longer"),
        pytest.param(OWN_STATUS, 404, id="error"),
    ],
)
def test_other_app_on_port_is_not_taken_for_this_app(
    launch: Launch, capsys: pytest.CaptureFixture[str], body: bytes, status: int
) -> None:
    with serving(body, status) as port:
        assert launch(port, "--open-browser") == 1

    message = capsys.readouterr().err
    assert f"起動できませんでした。ポート {port} を、ほかのアプリが使っているか" in message
    assert ".env の SES_PORT に別の番号" in message
    assert launch.opened_urls == []
    assert launch.server_ports == []
    assert not launch.data_dir.exists()


@pytest.mark.parametrize("host", ["127.0.0.1", ""])
def test_silent_app_on_port_is_detected(
    monkeypatch: pytest.MonkeyPatch, launch: Launch, capsys: pytest.CaptureFixture[str], host: str
) -> None:
    """接続を受け付けるだけで、応答しないアプリ。空文字は、すべてのアドレスで待ち受けることを表す。"""
    monkeypatch.setattr(launcher, "STATUS_TIMEOUT_SECONDS", 0.2)
    with socket.create_server((host, 0)) as other:
        port = other.getsockname()[1]

        assert launch(port) == 1

    assert f"ポート {port} を、ほかのアプリが使っているか" in capsys.readouterr().err
    assert launch.server_ports == []


def test_port_is_checked_on_lan_address_too() -> None:
    """使用中の代わりに、割り当てられないアドレス（文書での例のためのもの）で確かめる。

    Linux では、LAN のアドレスだけが使用中でも、すべてのアドレスでの確認で分かり、Windows では分からない。
    """
    port = free_port()

    assert launcher.is_port_free(port)
    assert launcher.is_port_free(port, "127.0.0.2")
    assert not launcher.is_port_free(port, "192.0.2.10")


def test_app_started_at_the_same_time_is_detected(tmp_path: Path) -> None:
    """空きを確かめた後で、もう 1 つのほうが先にポートを使い始めた場合。画面は 1 度だけ開く。"""
    setup = PRINT_OPENED + "app.is_port_free = lambda *_: True"
    with serving(OWN_STATUS) as port, run_app(tmp_path, "--open-browser", port=port, setup=setup) as started:
        assert started.process.wait(30) == 0
        assert started.log.count("opened:") == 1
        assert f"すでに起動しています。起動中の画面は http://127.0.0.1:{port}/ で開けます" in started.log


@pytest.mark.parametrize("arguments", [[], ["--open-browser"]])
def test_browser_opens_after_app_responds_only_when_requested(tmp_path: Path, arguments: list[str]) -> None:
    with run_app(tmp_path, *arguments, setup=PRINT_OPENED) as started:
        expected = [f"opened: http://127.0.0.1:{started.port}/ 200"] if arguments else []
        deadline = time.monotonic() + (10 if arguments else 1)
        while time.monotonic() < deadline and not (expected and expected[0] in started.log):
            time.sleep(0.05)

        assert [line for line in started.log.splitlines() if line.startswith("opened:")] == expected


def test_address_is_shown_when_browser_cannot_be_opened(
    monkeypatch: pytest.MonkeyPatch, launch: Launch, running_app: RunningApp, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(webbrowser, "open", lambda _: False)

    assert launch(running_app.port, "--open-browser") == 0

    url = f"http://127.0.0.1:{running_app.port}/"
    assert f"ブラウザを開けませんでした。{url} を、ブラウザで開いてください" in capsys.readouterr().out


def test_app_can_be_started_again_right_after_stopping(tmp_path: Path) -> None:
    with run_app(tmp_path) as first:
        connection = connect(first.port, "websocket")
        first.interrupt()
        first.process.wait(STOP_LIMIT_SECONDS)
        connection.close()

    with run_app(tmp_path, port=first.port) as second:
        assert second.process.poll() is None
