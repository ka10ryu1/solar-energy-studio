"""アプリを起動する。`python -m solar_energy_studio` で実行する。Windows の start.cmd も、これを実行する。"""

import argparse
import logging
import signal
import sys
from collections.abc import Sequence
from concurrent.futures import Future
from datetime import datetime, timedelta

from nicegui import app, ui
from starlette.formparsers import MultiPartParser

from solar_energy_studio.config import (
    MAX_IMPORT_BYTES,
    PORT_ENV,
    AppConfig,
    ConfigError,
    load_app_config,
    load_env_file,
)
from solar_energy_studio.gui.page import create_root
from solar_energy_studio.launcher import (
    HOST,
    add_status_route,
    build_url,
    close_connections_on_exit,
    is_app_running,
    is_port_free,
    open_browser,
    open_browser_when_ready,
    say,
    stop_on_interrupt,
)
from solar_energy_studio.loading import describe_failure, name_cause, start_loading
from solar_energy_studio.models import JST
from solar_energy_studio.request_guard import RequestGuard
from solar_energy_studio.storage.database import StorageError
from solar_energy_studio.store import EnergyStore

# NiceGUI の既定の 3 秒では、スマートフォンでアプリを切り替えたときなどに、画面が読み込み直されて選択した状態を失う
RECONNECT_TIMEOUT_SECONDS = 600.0
# 止めるときに、応答を返し終えていない要求を待つ上限。既定では、上限がない
SHUTDOWN_TIMEOUT_SECONDS = 3

# このファイルの __name__ は、実行すると「__main__」になる
logger = logging.getLogger("solar_energy_studio.main")


def main(arguments: Sequence[str] = ()) -> int:
    """設定を読み、画面のサーバーを起動する。サーバーが止まるまで戻らない。

    同じポートでこのアプリが動いていれば、新しく起動せず、そのまま正常に終わる。

    Args:
        arguments: コマンドラインの引数。

    Returns:
        終了コード。起動できないか、データの準備に失敗すれば 1。
    """
    parser = argparse.ArgumentParser(prog="python -m solar_energy_studio", description="Solar Energy Studio を起動する")
    parser.add_argument("--open-browser", action="store_true", help="起動したら、既定のブラウザで画面を開く")
    open_browser_requested: bool = parser.parse_args(arguments).open_browser
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("solar_energy_studio").setLevel(logging.INFO)
    try:
        load_env_file()
        config = load_app_config()
        if not is_port_free(config.port):
            return _handle_busy_port(config.port, open_browser_requested)

        return _start(config, open_browser_requested)
    except (ConfigError, StorageError) as error:
        return _report_failure(error)
    except KeyboardInterrupt:
        # Ctrl+C は通常の止め方なので、エラーとして表示しない
        return 0


def _start(config: AppConfig, open_browser_requested: bool) -> int:
    # 途中の日を含めると集計が半端になるため、架空データは前日までとする
    yesterday = (datetime.now(JST) - timedelta(days=1)).date()
    loaded = start_loading(config.database_path, yesterday)
    # 登録した関数は、サーバーを止められる状態になってから呼ばれる。準備が先に失敗していても、そこで止まる
    app.on_startup(lambda: loaded.add_done_callback(_stop_server_on_failure))
    app.on_startup(lambda: stop_on_interrupt(lambda: _is_saving(loaded)))
    app.on_startup(close_connections_on_exit)
    if open_browser_requested:
        app.on_startup(lambda: open_browser_when_ready(config.port))

    # サーバーが動いている間は stop_on_interrupt の処理に変わり、止まるとここで決めた処理に戻る。
    # 止まった後も、最初の読み込みが終わるのを待つことがあるため、Ctrl+C を続けて押されても途中で終わらせない
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        _run_server(loaded, config.port)
    except SystemExit:
        # NiceGUI は、ポートを使えないときなどに、英語のログだけを残して終了しようとする。
        # ほぼ同時に 2 回起動すると、先に空きを確かめていても、ここで失敗する
        return _handle_busy_port(config.port, open_browser_requested)

    # 読み込みの途中で止めた場合は、終わるのを待つ。失敗していれば、止めた後でも理由を示す
    failure = loaded.exception()
    if failure is not None:
        return _report_failure(failure)

    say("停止しました。")
    return 0


def _handle_busy_port(port: int, open_browser_requested: bool) -> int:
    if is_app_running(port):
        logger.info("already running: port=%d", port)
        say(f"すでに起動しています。起動中の画面は {build_url(port)} で開けます。")
        if open_browser_requested:
            open_browser(port)

        return 0

    logger.error("startup failed: error=port_unavailable port=%d", port)
    sys.stderr.write(
        f"起動できませんでした。ポート {port} を、ほかのアプリが使っているか、OS が予約しています。"
        f".env の {PORT_ENV} に別の番号（例: 8081）を指定して、起動し直してください\n"
    )
    return 1


def _is_saving(loaded: Future[EnergyStore]) -> bool:
    return loaded.done() and loaded.exception() is None and loaded.result().is_saving


def _stop_server_on_failure(loaded: Future[EnergyStore]) -> None:
    if loaded.exception() is not None:
        # シグナルを使わない止め方なので、OS による違いを考えなくてよい
        app.shutdown()


def _report_failure(error: BaseException) -> int:
    logger.error("startup failed: error=%s", name_cause(error))
    sys.stderr.write(f"起動できませんでした。{describe_failure(error)}\n")
    return 1


def _run_server(loaded: Future[EnergyStore], port: int) -> None:
    # 既定では、1 MB を超えるファイルを受け取ると、OS の一時フォルダに写しを作る。アプリが強制終了すると残るため、
    # 取り込める大きさまではメモリに置く
    MultiPartParser.spool_max_size = MAX_IMPORT_BYTES
    # この PC で開いた別の Web サイトからは、HOST だけに限っても接続できる。NiceGUI には接続元を限る設定がない
    app.add_middleware(RequestGuard, allowed_hosts=(f"{HOST}:{port}", f"localhost:{port}"))
    add_status_route()
    logger.info("server starting: url=%s", build_url(port))
    say(f"{build_url(port)} で画面を開けます。止めるときは、このウィンドウで Ctrl+C を押してください。")
    ui.run(
        create_root(loaded),
        host=HOST,
        port=port,
        title="Solar Energy Studio",
        language="ja",
        reload=False,
        show=False,
        show_welcome_message=False,
        reconnect_timeout=RECONNECT_TIMEOUT_SECONDS,
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_SECONDS,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
