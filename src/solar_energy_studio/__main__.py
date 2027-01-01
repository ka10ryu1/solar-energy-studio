"""アプリを起動する。`python -m solar_energy_studio` で実行する。"""

import logging
import sys
from concurrent.futures import Future
from datetime import datetime, timedelta

from nicegui import app, ui
from starlette.formparsers import MultiPartParser

from solar_energy_studio.config import MAX_IMPORT_BYTES, load_app_config, load_env_file
from solar_energy_studio.gui.page import create_root
from solar_energy_studio.loading import describe_failure, name_cause, start_loading
from solar_energy_studio.models import JST
from solar_energy_studio.request_guard import RequestGuard
from solar_energy_studio.storage.database import StorageError
from solar_energy_studio.store import EnergyStore

# 起動した PC からだけ開けるようにする。NiceGUI の既定では、LAN 内のほかの端末からも開ける
HOST = "127.0.0.1"
PORT = 8080
# NiceGUI の既定の 3 秒では、スマートフォンでアプリを切り替えたときなどに、画面が読み込み直されて選択した状態を失う
RECONNECT_TIMEOUT_SECONDS = 600.0

# このファイルの __name__ は、実行すると「__main__」になる
logger = logging.getLogger("solar_energy_studio.main")


def main() -> int:
    """DB を準備し、画面のサーバーを起動する。サーバーが止まるまで戻らない。

    Returns:
        終了コード。起動できないか、データの準備に失敗すれば 1。
    """
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("solar_energy_studio").setLevel(logging.INFO)
    load_env_file()
    # 途中の日を含めると集計が半端になるため、架空データは前日までとする
    yesterday = (datetime.now(JST) - timedelta(days=1)).date()
    try:
        loaded = start_loading(load_app_config().database_path, yesterday)
    except StorageError as error:
        return _report_failure(error)

    # 登録した関数は、サーバーを止められる状態になってから呼ばれる。準備が先に失敗していても、そこで止まる
    app.on_startup(lambda: loaded.add_done_callback(_stop_server_on_failure))
    exit_code = _run_server(loaded)
    failure = loaded.exception() if loaded.done() else None
    if exit_code == 0 and failure is not None:
        return _report_failure(failure)

    return exit_code


def _stop_server_on_failure(loaded: Future[EnergyStore]) -> None:
    if loaded.exception() is not None:
        # シグナルを使わない止め方なので、OS による違いを考えなくてよい
        app.shutdown()


def _report_failure(error: BaseException) -> int:
    logger.error("startup failed: error=%s", name_cause(error))
    sys.stderr.write(f"起動できませんでした。{describe_failure(error)}\n")
    return 1


def _run_server(loaded: Future[EnergyStore]) -> int:
    # 既定では、1 MB を超えるファイルを受け取ると、OS の一時フォルダに写しを作る。アプリが強制終了すると残るため、
    # 取り込める大きさまではメモリに置く
    MultiPartParser.spool_max_size = MAX_IMPORT_BYTES
    # この PC で開いた別の Web サイトからは、HOST だけに限っても接続できる。NiceGUI には接続元を限る設定がない
    app.add_middleware(RequestGuard, allowed_hosts=(f"{HOST}:{PORT}", f"localhost:{PORT}"))
    logger.info("server starting: url=http://%s:%d/", HOST, PORT)
    try:
        ui.run(
            create_root(loaded),
            host=HOST,
            port=PORT,
            title="Solar Energy Studio",
            language="ja",
            reload=False,
            show=False,
            show_welcome_message=False,
            reconnect_timeout=RECONNECT_TIMEOUT_SECONDS,
        )
    except SystemExit:
        # NiceGUI は、ポートを使えないときなどに、英語のログだけを残して終了しようとする
        sys.stderr.write(
            f"画面のサーバーを起動できませんでした。ポート {PORT} を、起動済みのこのアプリか、"
            "ほかのアプリが使っていないか確かめてください\n"
        )
        return 1
    except KeyboardInterrupt:
        # Ctrl+C は通常の止め方なので、エラーとして表示しない
        logger.info("server stopped")

    return 0


if __name__ == "__main__":
    sys.exit(main())
