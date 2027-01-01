"""起動に伴う確認。ポートの空きと二重の起動を調べ、応答を確かめてからブラウザを開き、止めるときに接続を閉じる。"""

import asyncio
import errno
import http.client
import json
import logging
import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from nicegui import app, core
from nicegui.server import Server

# 既定では、起動した PC からだけ開けるようにする。NiceGUI の既定では、LAN 内のほかの端末からも開ける
HOST = "127.0.0.1"
# 同じポートで動いているのが、このアプリかどうかを見分けるための入口
STATUS_PATH = "/ses-status"
STATUS = {"app": "solar-energy-studio"}
# 起動した直後は、データの読み込みで応答が遅れることがある
STATUS_TIMEOUT_SECONDS = 5.0
POLL_INTERVAL_SECONDS = 0.1
# 保存が終わってから、その結果が画面に届くまでの余裕
SHOW_RESULT_SECONDS = 0.5


def build_url(port: int, host: str = HOST) -> str:
    """画面を開くアドレスを返す。"""
    return f"http://{host}:{port}/"


def is_port_free(port: int, lan_address: str | None = None) -> bool:
    """そのポートで待ち受けているプログラムがないかを、実際に割り当てられるかで確かめる。

    Windows では、すべてのアドレスで待ち受けるプログラムがいても、HOST だけを指定すれば割り当てられてしまう。
    そのプログラムの画面を横取りしないよう、すべてのアドレス（空文字）でも確かめる。待ち受けは始めない。

    Args:
        port: 確かめるポート番号。
        lan_address: LAN でも待ち受けるなら、そのアドレス。Windows では、ここだけが使用中でも、ほかは割り当てられる。
    """
    return all(_can_bind(host, port) for host in ("", HOST, lan_address) if host is not None)


def _can_bind(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        # Linux では、付けないと、止めた直後に起動し直せない。Windows では、付けると使用中でも割り当てられてしまう
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            probe.bind((host, port))
        except OSError:
            return False

    return True


def is_app_running(port: int) -> bool:
    """そのポートで、このアプリが応答するかを確かめる。ほかのフォルダから起動したものも含む。"""
    connection = http.client.HTTPConnection(HOST, port, timeout=STATUS_TIMEOUT_SECONDS)
    try:
        connection.request("GET", STATUS_PATH)
        response = connection.getresponse()
        # 別のアプリは、大きな応答を返しうる
        body = response.read(1000)
    except OSError, http.client.HTTPException:
        return False
    finally:
        connection.close()

    return response.status == HTTPStatus.OK and body == json.dumps(STATUS, separators=(",", ":")).encode()


def listen_on_lan(address: str) -> None:
    """LAN のアドレスでも待ち受けるようにする。サーバーの起動の処理の中（待ち受けを始める前）で呼ぶ。

    すべてのアドレス（0.0.0.0）では、PC がつながっているすべてのネットワークから同時に届くため、2 つだけに限る。
    ポートが使用中なら、サーバーはどちらでも待ち受けずに終わる。アドレスが PC からなくなっていると、標準の asyncio
    （Windows）では、それを飛ばして HOST だけで動くため、`is_listening_on` で確かめる。uvloop（Linux）では終わる。

    Args:
        address: LAN での、この PC のアドレス。
    """
    # NiceGUI の `ui.run` は、アドレスを 1 つしか受け取らない。uvicorn は、この値をそのまま asyncio に渡し、asyncio は
    # 複数のアドレスを受け取れる。uvicorn の型では 1 つの文字列だけなので、型を決めずに扱う
    config: Any = Server.instance.config
    config.host = [HOST, address]


async def is_listening_on(address: str) -> bool:
    """サーバーが動き始めるのを待ち、そのアドレスで待ち受けているかを返す。サーバーの起動の処理の中で呼ぶ。"""
    while not Server.instance.started:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)

    sockets = [listener for server in Server.instance.servers for listener in server.sockets]
    return any(listener.getsockname()[0] == address for listener in sockets)


def hide_address_in_listen_error(record: logging.LogRecord) -> bool:
    """待ち受けに失敗したときの uvicorn の記録を、失敗の種類だけにする。uvicorn のロガーのフィルターとして使う。

    そのままでは、LAN でのこの PC のアドレスを含む例外の文が、端末に出る。
    """
    if isinstance(record.msg, OSError):
        record.msg = f"listen failed: error={errno.errorcode.get(record.msg.errno or 0, 'unknown')}"

    return True


def add_status_route() -> None:
    """このアプリだと見分けられる応答を返す入口を、サーバーに加える。"""

    @app.get(STATUS_PATH)
    def get_status() -> dict[str, str]:
        return STATUS


def open_browser(port: int) -> None:
    """既定のブラウザで画面を開く。開けなければ、アドレスを示す。"""
    if not webbrowser.open(build_url(port)):
        say(f"ブラウザを開けませんでした。{build_url(port)} を、ブラウザで開いてください。")


def open_browser_when_ready(port: int) -> None:
    """アプリが応答するまで待ってから、ブラウザを開く。サーバーの起動の処理の中で呼ぶ。待つのは、別のスレッドで行う。"""

    def wait_and_open() -> None:
        # ほぼ同時に起動した、もう 1 つのアプリの応答では開かないように、自分のサーバーが動き始めたことも確かめる
        while not (Server.instance.started and is_app_running(port)):
            time.sleep(POLL_INTERVAL_SECONDS)

        open_browser(port)

    # 起動に失敗したときは、待つのをやめて終われるようにする
    threading.Thread(target=wait_and_open, name="open-browser", daemon=True).start()


async def stop_on_interrupt(is_saving: Callable[[], bool]) -> None:
    """Ctrl+C を押されたら、取り込みの保存が終わるのを待ってから、サーバーを止める。サーバーの起動の処理の中で呼ぶ。

    サーバーを先に止めると、保存の結果を画面に伝える処理が取り消され、保存に失敗しても、だれにも分からない。

    何度押しても、同じ後片付けをして止まる。uvicorn の既定では、2 回目で後片付けを飛ばして終わり、英語の長いエラーを
    表示する。

    Args:
        is_saving: 取り込みを保存している途中かどうかを返す関数。
    """
    interrupted = threading.Event()
    # サーバーが止まると、uvicorn が、起動する前の処理に戻す
    signal.signal(signal.SIGINT, lambda *_: interrupted.set())
    while not interrupted.is_set():
        await asyncio.sleep(POLL_INTERVAL_SECONDS)

    # 待つ間に次の保存が始まっていれば、それも待つ
    while is_saving():
        say("保存が終わるのを待ってから止めます…")
        while is_saving():
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

        await asyncio.sleep(SHOW_RESULT_SECONDS)

    app.shutdown()


async def close_connections_on_exit() -> None:
    """サーバーが止まり始めたら、画面との接続をすべて閉じる。

    WebSocket を使えないブラウザとの接続（ポーリング）では、サーバーは要求を受け取ったまま、次に送るものができるまで
    応答を待たせる。サーバーは、応答を返し終えるまで止まらない。送るものがなければ、reconnect_timeout の 8 割
    （600 秒なら 8 分）の間隔で送る確認まで待つことになるため、接続を閉じて、応答を返させる。
    """
    while not Server.instance.should_exit:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)

    if core.sio.eio.sockets:
        await core.sio.eio.disconnect()


def say(message: str) -> None:
    """起動したウィンドウに、利用者向けの文を表示する。"""
    sys.stdout.write(f"{message}\n")
    sys.stdout.flush()
