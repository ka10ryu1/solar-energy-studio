"""起動時に DB を準備し、画面で使うデータを読み込む。"""

import logging
import sqlite3
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import date, datetime
from pathlib import Path
from typing import Any

from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.demo import INTERVAL_MINUTES, generate_readings
from solar_energy_studio.models import JST, SourceKind
from solar_energy_studio.storage.database import StorageError, open_database
from solar_energy_studio.storage.imports import ImportData, save_import
from solar_energy_studio.storage.readings import StoredReading, read_readings

logger = logging.getLogger(__name__)

# 計測元のすべての計測値を読み出すための範囲
_FIRST = datetime(1970, 1, 1, tzinfo=JST)
_LAST = datetime(9999, 1, 1, tzinfo=JST)


def start_loading(database_path: Path, last_day: date) -> Future[EnergyData]:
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

    def load() -> EnergyData:
        with open_database(database_path) as conn:
            opened.set_result(None)
            try:
                return _load_demo(conn, last_day)
            except sqlite3.Error as error:
                raise StorageError(_describe_database_error(error)) from error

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
    """準備に失敗した理由を、利用者向けの文で返す。"""
    if isinstance(error, StorageError):
        return str(error)

    # 想定外の例外の本文には、値やパスが含まれうるため、種類だけを出す
    return f"想定外のエラーが起きました（{type(error).__name__}）"


def _describe_database_error(error: sqlite3.Error) -> str:
    # sqlite3 モジュール自身が出す例外には、SQLite のエラー番号がない。下位 8 ビットが大まかな種類を表す
    match getattr(error, "sqlite_errorcode", 0) & 0xFF:
        case sqlite3.SQLITE_FULL:
            return "データの保存先の空き容量が足りません"
        case sqlite3.SQLITE_READONLY:
            return (
                "DB に書き込めません。DB のファイルと保存先のフォルダが、読み取り専用になっていないか確かめてください"
            )
        case _:
            return "DB を読み書きできませんでした。ほかの処理が使用中か、保存先に問題がある可能性があります"


def _load_demo(conn: sqlite3.Connection, last_day: date) -> EnergyData:
    readings = _read_demo(conn)
    if not readings:
        # 取り込みは、値が同じでも記録が 1 件増える。起動のたびに増えないよう、まだないときだけ作る
        save_import(conn, ImportData(SourceKind.DEMO, INTERVAL_MINUTES, "demo", generate_readings(last_day)))
        readings = _read_demo(conn)

    data = EnergyData(readings, INTERVAL_MINUTES)
    logger.info("data loaded: source=%s rows=%d", SourceKind.DEMO, len(readings))
    return data


def _read_demo(conn: sqlite3.Connection) -> list[StoredReading]:
    return read_readings(conn, SourceKind.DEMO, _FIRST, _LAST)
