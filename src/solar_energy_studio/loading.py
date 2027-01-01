"""起動時に DB を準備し、画面で使うデータを読み込む。"""

import logging
import sqlite3
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import date
from pathlib import Path
from typing import Any

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.config import ConfigError
from solar_energy_studio.demo import INTERVAL_MINUTES, generate_readings
from solar_energy_studio.models import SourceKind
from solar_energy_studio.storage.database import StorageError, describing_errors, open_database
from solar_energy_studio.storage.imports import ImportData, save_import
from solar_energy_studio.store import EnergyStore, load_data

logger = logging.getLogger(__name__)


def start_loading(database_path: Path, last_day: date) -> Future[EnergyStore]:
    """DB を開けることを確かめ、架空データの作成と読み込みを別のスレッドで続ける。

    DB は開くたびに全体の検査が走るため、ここで 1 度だけ開く。接続は開いたスレッドでしか使えないため、
    開いてから閉じるまでを、同じスレッドで行う。起動中も開いたままにはしない（Windows ではファイルがロックされる）。

    Args:
        database_path: DB の絶対パス。
        last_day: 架空データを作る場合の、最後の日。

    Returns:
        読み込みの結果。DB を開いた後の失敗は、ここから分かる。DB の読み書きの失敗は StorageError になる。

    Raises:
        StorageError: DB を開けなかった場合。
    """
    opened: Future[None] = Future()

    def load() -> EnergyStore:
        with open_database(database_path) as conn:
            opened.set_result(None)
            with describing_errors():
                demo = _load_demo(conn, last_day)
                actual = load_data(conn, SourceKind.ACTUAL)

        return EnergyStore(database_path, {SourceKind.ACTUAL: actual, SourceKind.DEMO: demo})

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="loading")
    loaded = executor.submit(load)
    executor.shutdown(wait=False)
    waiting: tuple[Future[Any], ...] = (opened, loaded)
    wait(waiting, return_when=FIRST_COMPLETED)
    if not opened.done():
        # 開けなかった理由を、ここから送出する
        loaded.result()

    return loaded


def describe_failure(error: BaseException) -> str:
    """失敗した理由を、利用者向けの文で返す。"""
    if isinstance(error, (ConfigError, StorageError)):
        return str(error)

    # 想定外の例外の本文には、値やパスが含まれうるため、種類だけを出す
    return f"想定外のエラーが起きました（{type(error).__name__}）"


def name_cause(error: BaseException) -> str:
    """失敗の原因の種類を、ログに書く名前で返す。本文には値やパスが含まれうるため、使わない。"""
    cause = error.__cause__ or error
    if isinstance(cause, StorageError) and cause.reason is not None:
        return cause.reason

    # SQLite の失敗は、例外の型だけでは、ロックと入出力エラーなどを見分けられない
    return getattr(cause, "sqlite_errorname", None) or type(cause).__name__


def _load_demo(conn: sqlite3.Connection, last_day: date) -> EnergyData | None:
    data = load_data(conn, SourceKind.DEMO)
    if data is not None:
        return data

    # 取り込みは、値が同じでも記録が 1 件増える。起動のたびに増えないよう、まだないときだけ作る
    save_import(conn, ImportData(SourceKind.DEMO, INTERVAL_MINUTES, "demo", generate_readings(last_day)))
    return load_data(conn, SourceKind.DEMO)
