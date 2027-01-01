"""アプリのサーバーを、別のプロセスで実際に起動するテストで共有する準備。"""

import base64
import http.client
import os
import socket
import subprocess
import sys
import time
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import nicegui

from solar_energy_studio.launcher import is_port_free

# 標準入力に 1 文字届くたびに、Ctrl+C を押したときと同じ割り込みを起こす。Windows では、別のプロセスに SIGINT を
# 送れないため。アップロードの受け口は、取り込みの画面を初めて開いたときに登録される。画面を開かずに試すため、
# 先に読み込む
RUN_APP = """
import _thread, os, sys, threading
from pathlib import Path
import nicegui.elements.upload
from solar_energy_studio import __main__ as app, config

def interrupt():
    while os.read(0, 1):
        _thread.interrupt_main()

threading.Thread(target=interrupt, daemon=True).start()
config.PROJECT_ROOT = Path(sys.argv[1])
{setup}
sys.exit(app.main(sys.argv[2:]))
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
    "status": ("GET", "/ses-status", {}),
    "static": ("GET", STATIC_FILE, {}),
    "polling": ("GET", SOCKET_IO + "polling", {}),
    "websocket": ("GET", SOCKET_IO + "websocket", HANDSHAKE),
    "upload": ("POST", "/_nicegui/client/unknown/upload/1", {"Content-Length": "0"}),
}
# 通した要求への、それぞれの入口に固有の応答。入口がないと、NiceGUI は代わりに画面を 200 で返すため、本文でも見分ける
ACCEPTED = {
    "page": (200, b"<title>Solar Energy Studio</title>"),
    "status": (200, b'{"app":"solar-energy-studio"}'),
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


def free_port() -> int:
    """今は空いているポートの番号を返す。"""
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])

        # ほかのアドレスでは、閉じた直後の接続が使っていることがある
        if is_port_free(port):
            return port


def server_environment() -> dict[str, str]:
    """起動するプロセスに渡す環境変数を返す。"""
    # pytest の中だと分かると、NiceGUI がテスト用の動作に変わる
    env = {name: value for name, value in os.environ.items() if not name.startswith(("PYTEST", "NICEGUI"))}
    return env | {"PYTHONIOENCODING": "utf-8"}


@dataclass(frozen=True)
class RunningApp:
    """起動したアプリ。"""

    port: int
    root: Path
    process: subprocess.Popen[bytes]

    @property
    def log(self) -> str:
        """端末への出力。"""
        return (self.root / "server.log").read_text(encoding="utf-8")

    def interrupt(self, times: int = 1) -> None:
        """Ctrl+C を、続けて times 回押したときと同じ割り込みを起こす。"""
        assert self.process.stdin is not None
        for _ in range(times):
            try:
                self.process.stdin.write(b".")
                self.process.stdin.flush()
            except OSError:
                # 続けて押している間に止まった
                return

            time.sleep(0.05)

    def wait_for(self, text: str) -> None:
        """端末に text が出力されるまで待つ。"""
        deadline = time.monotonic() + 30
        while text not in self.log:
            assert time.monotonic() < deadline, self.log
            time.sleep(0.05)


@contextmanager
def run_app(
    root: Path, *arguments: str, port: int | None = None, setup: str = "", env: Mapping[str, str] | None = None
) -> Generator[RunningApp]:
    """アプリを起動し、画面を返すようになるまで待つ。ブロックを抜けるときに、動いていれば止める。

    Args:
        root: 設定とデータを置くフォルダ。
        arguments: コマンドラインの引数。
        port: ポート番号。省略時は、空いている番号。
        setup: 起動する前に、そのプロセスで実行する Python の文。
        env: 加える環境変数。省略時は、LAN に公開しない。
    """
    port = port or free_port()
    settings = {"SES_DATA_DIR": str(root / "data"), "SES_PORT": str(port), "SES_LAN": "", "SES_LAN_ADDRESS": ""}
    with (
        (root / "server.log").open("wb") as log,
        subprocess.Popen(  # noqa: S603  このファイルで決めたコマンドだけを実行する
            [sys.executable, "-c", RUN_APP.replace("{setup}", setup), str(root), *arguments],
            env=server_environment() | settings | dict(env or {}),
            cwd=root,
            stdin=subprocess.PIPE,
            # 止まった後に、書き残しで失敗しないようにする
            bufsize=0,
            stdout=log,
            stderr=log,
        ) as process,
    ):
        started = RunningApp(port, root, process)
        try:
            _wait_until_started(started)
            yield started
        finally:
            process.kill()


def _wait_until_started(started: RunningApp) -> None:
    deadline = time.monotonic() + 60
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", started.port, timeout=30)
        try:
            connection.request("GET", "/")
            connection.getresponse().read()
        except ConnectionError:
            assert started.process.poll() is None, started.log
            assert time.monotonic() < deadline, "サーバーが起動しませんでした"
            time.sleep(0.05)
        else:
            return
        finally:
            connection.close()
