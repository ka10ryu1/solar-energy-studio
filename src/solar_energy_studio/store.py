"""画面で使うデータを持ち、取り込みと書き出しのときだけ DB を開く。"""

import logging
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from solar_energy_studio.analytics.periods import Period
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.models import JST, SourceKind
from solar_energy_studio.storage.database import StorageError, describing_errors, open_database
from solar_energy_studio.storage.imports import ImportData, ImportPlan, ImportReview, review_import, save_import
from solar_energy_studio.storage.readings import StoredReading, find_source, read_readings

logger = logging.getLogger(__name__)

# 計測元のすべての計測値を読み出すための範囲
_FIRST = datetime(1970, 1, 1, tzinfo=JST)
_LAST = datetime(9999, 1, 1, tzinfo=JST)


class ReloadError(StorageError):
    """取り込みは保存できたが、画面で使うデータを読み込み直せなかった。"""


@dataclass(frozen=True, slots=True)
class LoadedSource:
    """表示できる値がある計測元。period は、データの範囲。"""

    kind: SourceKind
    data: EnergyData
    period: Period


class EnergyStore:
    """読み込み済みの集計元。開いているすべての画面で共有する。

    DB を使う関数は、終わるまで戻らないため、画面とは別のスレッドで呼ぶ。接続は開いたスレッドでしか使えないため、
    関数ごとに開いて閉じる。
    """

    def __init__(self, database_path: Path, loaded: Mapping[SourceKind, EnergyData | None]) -> None:
        """読み込み済みの集計元を受け取る。

        Args:
            database_path: DB の絶対パス。
            loaded: 計測元の種類ごとの集計元。計測値がなければ None。
        """
        self._database_path = database_path
        self._loaded = dict(loaded)
        # 2 つの画面から続けて取り込んだときに、先に読み直した古い結果で上書きしない
        self._saving = threading.Lock()
        # 保存した後の読み込み直しに失敗し、DB より古いままの計測元
        self._outdated: set[SourceKind] = set()

    @property
    def sources(self) -> dict[SourceKind, LoadedSource]:
        """表示できる値がある計測元。実データを先に並べる。"""
        return {
            kind: LoadedSource(kind, data, data.period)
            for kind in SourceKind
            if (data := self._loaded.get(kind)) is not None and data.period is not None
        }

    @property
    def is_saving(self) -> bool:
        """取り込みを保存している途中か。"""
        return self._saving.locked()

    def review(self, data: ImportData) -> ImportReview:
        """取り込むと何が変わるかと、注意することを調べる。DB は変更しない。

        Raises:
            InvalidDataError: 区間の長さが、保存済みの計測値と違う場合。
            StorageError: DB を読めない場合。
        """
        with open_database(self._database_path) as conn, describing_errors():
            return review_import(conn, data)

    def save(self, data: ImportData, confirmed: ImportReview) -> ImportPlan:
        """計測値を保存し、集計元を読み込み直す。保存に失敗したら、DB も集計元も変えない。

        加わる行も変わる値もなければ、取り込みの記録だけを残し、集計元を差し替えない。
        表示中の画面が、中身の同じデータで描き直され、見ている位置を失うのを防ぐため。

        Returns:
            実際に保存した変更の内容。

        Raises:
            InvalidDataError: 区間の長さが、保存済みの計測値と違う場合。
            ReviewChangedError: 確認した後に DB が変わり、取り込みの内容が confirmed と違う場合。
            StorageError: 保存できない場合。
            ReloadError: 保存した後の、読み込み直しに失敗した場合。
        """
        with self._saving, open_database(self._database_path) as conn:
            with describing_errors():
                plan = save_import(conn, data, confirmed)

            kind = data.source_kind
            if plan.added or plan.changes:
                self._outdated.add(kind)

            if kind in self._outdated:
                try:
                    self._loaded[kind] = load_data(conn, kind)
                except Exception as error:
                    raise ReloadError("アプリを起動し直してください") from error

                self._outdated.remove(kind)

        return plan

    def read_all(self, kind: SourceKind) -> list[StoredReading]:
        """保存済みのすべての計測値を、時刻の順に返す。

        Raises:
            StorageError: DB を読めない場合。
        """
        with open_database(self._database_path) as conn, describing_errors():
            return read_readings(conn, kind, _FIRST, _LAST)


def load_data(conn: sqlite3.Connection, kind: SourceKind) -> EnergyData | None:
    """計測元のすべての計測値を、集計できる形で読み込む。計測値がなければ None を返す。"""
    source = find_source(conn, kind)
    readings = read_readings(conn, kind, _FIRST, _LAST)
    if source is None or not readings:
        return None

    logger.info("data loaded: source=%s rows=%d", kind, len(readings))
    return EnergyData(readings, source.interval_minutes)
