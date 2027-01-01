"""別の Web サイトからの接続を断る処理のテスト。アプリを実際に起動し、ブラウザが送る形の要求を直接送って確かめる。"""

import asyncio
import base64
import http.client
import logging
import subprocess
import sys
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import nicegui
import pytest
from page_helpers import warnings
from server_helpers import free_port, server_environment

from solar_energy_studio.request_guard import RequestGuard

# アップロードの受け口は、取り込みの画面を初めて開いたときに登録される。画面を開かずに試すため、先に読み込む
RUN_APP = """
import sys
from pathlib import Path
import nicegui.elements.upload
from solar_energy_studio import __main__ as app, config

config.PROJECT_ROOT = Path(sys.argv[1])
app.PORT = int(sys.argv[2])
sys.exit(app.main())
"""
SOCKET_IO = "/_nicegui_ws/socket.io/?EIO=4&transport="
HANDSHAKE = {
    "Connection": "Upgrade",
    "Upgrade": "websocket",
    "Sec-WebSocket-Version": "13",
    "Sec-WebSocket-Key": base64.b64encode(b"the sample nonce").decode(),
}
STATIC_FILE = f"/_nicegui/{nicegui.__version__}/static/nicegui.js"
ENTRIES: dict[str, tuple[str, str, dict[str, str]]] = {
    "page": ("GET", "/", {}),
    "static": ("GET", STATIC_FILE, {}),
    "polling": ("GET", SOCKET_IO + "polling", {}),
    "websocket": ("GET", SOCKET_IO + "websocket", HANDSHAKE),
    "upload": ("POST", "/_nicegui/client/unknown/upload/1", {"Content-Length": "0"}),
}
# 通した要求への、それぞれの入口に固有の応答。入口がないと、NiceGUI は代わりに画面を 200 で返すため、本文でも見分ける
ACCEPTED = {
    "page": (200, b"<title>Solar Energy Studio</title>"),
    "static": (200, b"window.socket = io("),
    "polling": (200, b'0{"sid":'),
    "websocket": (101, b""),
    # 存在しない画面へのアップロードなので、受け口が 404 を返す
    "upload": (404, b"Upload not found"),
}


@dataclass(frozen=True)
class Reply:
    """サーバーの応答。"""

    status: int
    headers: http.client.HTTPMessage
    body: bytes


@dataclass(frozen=True)
class Server:
    """起動したアプリ。"""

    port: int
    log_path: Path

    def send(self, entry: str, hosts: tuple[str, ...], origins: tuple[str, ...] = (), path: str | None = None) -> Reply:
        """Host と Origin を指定した数だけ付けて送る。`{port}` は、アプリのポートに置き換える。"""
        method, default_path, headers = ENTRIES[entry]
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.putrequest(method, path or default_path, skip_host=True)
            for name, values in (("Host", hosts), ("Origin", origins)):
                for value in values:
                    connection.putheader(name, value.format(port=self.port))

            for name, value in headers.items():
                connection.putheader(name, value)

            connection.endheaders()
            response = connection.getresponse()
            return Reply(response.status, response.headers, response.read())
        finally:
            connection.close()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    with run_server(tmp_path_factory.mktemp("server")) as started:
        yield started


@contextmanager
def run_server(root: Path) -> Generator[Server]:
    started = Server(free_port(), root / "server.log")
    with (
        started.log_path.open("w", encoding="utf-8") as log,
        subprocess.Popen(  # noqa: S603  このファイルで決めたコマンドだけを実行する
            [sys.executable, "-c", RUN_APP, str(root), str(started.port)],
            env=server_environment() | {"SES_DATA_DIR": str(root / "data")},
            cwd=root,
            stdout=log,
            stderr=log,
        ) as process,
    ):
        try:
            _wait_until_started(started, process)
            yield started
        finally:
            process.kill()


def _wait_until_started(server: Server, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 60
    while True:
        try:
            server.send("page", ("127.0.0.1:{port}",))
        except ConnectionError:
            assert process.poll() is None, server.log_path.read_text(encoding="utf-8")
            assert time.monotonic() < deadline, "サーバーが起動しませんでした"
            time.sleep(0.05)
        else:
            return


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("host", ["127.0.0.1:{port}", "localhost:{port}"])
@pytest.mark.parametrize("has_origin", [True, False])
def test_own_page_is_accepted(server: Server, entry: str, host: str, has_origin: bool) -> None:
    """アドレスを直接開いたときなどは Origin が付かないため、ない場合も通す。"""
    reply = server.send(entry, (host,), (f"http://{host}",) if has_origin else ())

    status, content = ACCEPTED[entry]
    assert reply.status == status
    assert content in reply.body


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    "origins",
    [
        pytest.param(("http://evil.example",), id="other site"),
        pytest.param(("http://127.0.0.1:1",), id="other port"),
        pytest.param(("http://127.0.0.1",), id="no port"),
        pytest.param(("http://localhost:{port}",), id="other name of this computer"),
        pytest.param(("https://127.0.0.1:{port}",), id="other scheme"),
        pytest.param(("http://127.0.0.1:{port}.evil.example",), id="own address as prefix"),
        pytest.param(("null",), id="null"),
        pytest.param(("",), id="empty"),
        pytest.param(("http://127.0.0.1:{port}", "http://evil.example"), id="own first"),
        pytest.param(("http://127.0.0.1:{port}", "http://127.0.0.1:{port}"), id="own twice"),
    ],
)
def test_other_origin_is_rejected(server: Server, entry: str, origins: tuple[str, ...]) -> None:
    assert server.send(entry, ("127.0.0.1:{port}",), origins).status == 403


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    "host",
    [
        pytest.param("evil.example:{port}", id="other name"),
        pytest.param("127.0.0.1:1", id="other port"),
        pytest.param("127.0.0.1", id="no port"),
        pytest.param("localhost:{port}.evil.example", id="own address as prefix"),
        pytest.param("0.0.0.0:{port}", id="any address"),
    ],
)
def test_other_host_is_rejected(server: Server, entry: str, host: str) -> None:
    """DNS リバインディングでは、攻撃者の名前が Host と Origin の両方に入り、同じオリジンに見える。"""
    assert server.send(entry, (host,)).status == 403
    assert server.send(entry, (host,), (f"http://{host}",)).status == 403


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("hosts", [(), ("127.0.0.1:{port}", "127.0.0.1:{port}"), ("127.0.0.1:{port}", "evil.example")])
def test_missing_or_repeated_host_is_rejected(server: Server, entry: str, hosts: tuple[str, ...]) -> None:
    # WebSocket では、アプリに届く前に、サーバーが 400 で断る
    assert server.send(entry, hosts).status == (400 if entry == "websocket" else 403)


@pytest.mark.parametrize("entry", ["page", "static", "polling", "upload"])
def test_framing_by_other_sites_is_forbidden(server: Server, entry: str) -> None:
    reply = server.send(entry, ("127.0.0.1:{port}",))

    assert reply.headers["Content-Security-Policy"] == "frame-ancestors 'none'"


def test_rejection_is_not_reused_from_browser_cache(server: Server) -> None:
    """静的ファイルを断った応答が、同じ URL を開くアプリ自身の画面に使い回されると、画面が壊れる。"""
    reply = server.send("static", ("127.0.0.1:{port}",), ("http://evil.example",))

    assert reply.status == 403
    assert "Origin" in reply.headers["Vary"]


def test_rejection_is_logged_without_received_text(tmp_path: Path) -> None:
    """同じ理由は 60 秒に 1 度しか残らない。ほかのテストの後では書かれないため、専用のサーバーで確かめる。"""
    with run_server(tmp_path) as server:
        server.send("websocket", ("secret-host.example",), path="/secret-path")
        server.send("page", ("127.0.0.1:{port}",), ("http://secret-origin.example",), path="/secret-path")
        log = server.log_path.read_text(encoding="utf-8")

    assert log.count("request rejected: reason=host_not_allowed\n") == 1
    assert log.count("request rejected: reason=origin_not_allowed\n") == 1
    assert "secret" not in log


def test_repeated_rejections_do_not_flood_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    now = 1000.0
    monkeypatch.setattr(time, "monotonic", lambda: now)
    caplog.set_level(logging.WARNING)
    guard = RequestGuard(_unreachable, allowed_hosts=["127.0.0.1:8080"])
    by_host = [(b"host", b"evil.example")]
    by_origin = [(b"host", b"127.0.0.1:8080"), (b"origin", b"http://evil.example")]

    for headers in (by_host, by_host, by_origin, by_host, by_origin):
        assert _status(guard, headers) == 403

    # 別の理由は、先に残した理由に隠れない
    once_each = ["request rejected: reason=host_not_allowed", "request rejected: reason=origin_not_allowed"]
    assert warnings(caplog) == once_each

    now += 59.9
    _status(guard, by_host)
    assert warnings(caplog) == once_each

    now += 0.1
    _status(guard, by_host)
    assert warnings(caplog) == [*once_each, once_each[0]]


async def _unreachable(*_: Any) -> None:
    pytest.fail("断る要求が、アプリに届きました")


def _status(guard: RequestGuard, headers: list[tuple[bytes, bytes]]) -> int:
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        sent.append(message)

    asyncio.run(guard({"type": "http", "method": "GET", "path": "/", "headers": headers}, receive, send))
    return int(sent[0]["status"])
