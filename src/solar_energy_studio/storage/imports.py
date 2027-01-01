"""計測値を取り込む。何が変わるかの計算（plan_import・review_import）と、保存（save_import）を分ける。"""

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum

from solar_energy_studio.models import (
    SOURCE_LABELS,
    InvalidDataError,
    Item,
    Reading,
    SourceKind,
    ValueChange,
    is_aware,
)
from solar_energy_studio.storage.database import transaction
from solar_energy_studio.storage.readings import Source, find_source, list_imports, read_readings, to_unix

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ImportData:
    """1 回で取り込むデータ。1 つでも不正な内容があれば、全体を受け付けない。

    Attributes:
        source_kind: 取り込み先の計測元。
        interval_minutes: 区間の長さ（分）。
        format: データの形式の名前。
        readings: 計測値。順序は問わない。
        file_name: 元のファイルの名前。フォルダのパスは含めない。
        file_sha256: 元のファイルの SHA-256（16 進数の小文字）。
        file_modified_at: 元のファイルの更新日時。取得できなければ None。

    Raises:
        InvalidDataError: 区間の長さ、時刻、ファイルの情報のどれかが不正な場合。
    """

    source_kind: SourceKind
    interval_minutes: int
    format: str
    readings: tuple[Reading, ...]
    file_name: str | None = None
    file_sha256: str | None = None
    file_modified_at: datetime | None = None

    def __post_init__(self) -> None:
        minutes = self.interval_minutes
        if type(minutes) is not int or minutes <= 0 or 60 % minutes != 0:
            raise InvalidDataError("区間の長さは、60 を割り切る分数で指定してください")

        starts = [to_unix(reading.start_at) for reading in self.readings]
        if any(reading.start_at.microsecond for reading in self.readings) or any(s % (minutes * 60) for s in starts):
            raise InvalidDataError("時刻が、区間の長さの倍数になっていない行があります")

        if len(set(starts)) != len(starts):
            raise InvalidDataError("同じ時刻の行が 2 つ以上あります")

        if self.file_name is not None and re.search(r"[/\\]", self.file_name):
            raise InvalidDataError("ファイル名に、フォルダのパスを含めないでください")

        if self.file_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", self.file_sha256):
            raise InvalidDataError("ファイルの SHA-256 の形式が正しくありません")

        if self.file_modified_at is not None and not is_aware(self.file_modified_at):
            raise InvalidDataError("ファイルの更新日時は、タイムゾーンのある日時で指定してください")


@dataclass(frozen=True)
class ImportPlan:
    """取り込みで変わる内容。

    Attributes:
        added: 加える行。
        updated: 値が変わる行の新しい値。空欄の項目は、保存するときに以前の値を残す。
        changes: 変わる値。欠損の補完を含む。
        kept_values: 新しい値が空欄のため、以前の値を残す数。
    """

    added: tuple[Reading, ...]
    updated: tuple[Reading, ...]
    changes: tuple[ValueChange, ...]
    kept_values: int

    @property
    def added_rows(self) -> int:
        """加える行の数。"""
        return len(self.added)

    @property
    def changed_values(self) -> int:
        """変わる値の数。"""
        return len(self.changes)

    @property
    def overwritten_values(self) -> int:
        """変わる値のうち、以前の値を別の値に置き換える数。欠損の補完は含まない。"""
        return sum(change.old_wh is not None for change in self.changes)


class Caution(Enum):
    """取り込む前に、利用者に確かめてもらうこと。どれも、取り込みを禁止するものではない。"""

    SAME_FILE = "same_file"
    OLDER_FILE = "older_file"
    UNKNOWN_AGE = "unknown_age"


@dataclass(frozen=True)
class ImportReview:
    """取り込む前の確認に使う内容。"""

    plan: ImportPlan
    cautions: frozenset[Caution]


class ReviewChangedError(Exception):
    """確認した後に DB が変わり、取り込みの内容が確認したものと違う。review は、計算し直した内容。"""

    def __init__(self, review: ImportReview) -> None:
        super().__init__("確認した後に、取り込みの内容が変わりました")
        self.review = review


def plan_import(conn: sqlite3.Connection, data: ImportData) -> ImportPlan:
    """取り込むと何が変わるかを計算する。DB は変更しない。

    Raises:
        InvalidDataError: 区間の長さが、保存済みの計測値と違う場合。
    """
    source = find_source(conn, data.source_kind)
    if source is not None and source.interval_minutes != data.interval_minutes and _has_readings(conn, source):
        raise InvalidDataError("区間の長さが、取り込み済みのデータと違います")

    stored = _read_stored(conn, data)
    added: list[Reading] = []
    updated: list[Reading] = []
    changes: list[ValueChange] = []
    kept_values = 0
    for reading in data.readings:
        before = stored.get(reading.start_at)
        if before is None:
            added.append(reading)
            continue

        reading_changes, kept = _compare(before, reading)
        kept_values += kept
        if reading_changes:
            changes.extend(reading_changes)
            updated.append(reading)

    return ImportPlan(tuple(added), tuple(updated), tuple(changes), kept_values)


def review_import(conn: sqlite3.Connection, data: ImportData) -> ImportReview:
    """取り込むと何が変わるかと、注意することを調べる。DB は変更しない。

    条件と理由は docs/architecture.md の「取り込みの規則」にある。

    Raises:
        InvalidDataError: 区間の長さが、保存済みの計測値と違う場合。
    """
    plan = plan_import(conn, data)
    records = list_imports(conn, data.source_kind)
    cautions: set[Caution] = set()
    if data.file_sha256 is not None and any(record.file_sha256 == data.file_sha256 for record in records):
        cautions.add(Caution.SAME_FILE)

    if plan.overwritten_values:
        modified_at = data.file_modified_at
        # SHA-256 がない記録は、ファイルからの取り込みではなく、アプリが作った架空データなので比べない
        imported = [record.file_modified_at for record in records if record.file_sha256 is not None]
        latest = max((time for time in imported if time is not None), default=None)
        if modified_at is not None and latest is not None and modified_at < latest:
            cautions.add(Caution.OLDER_FILE)
        elif modified_at is None or None in imported:
            cautions.add(Caution.UNKNOWN_AGE)

    return ImportReview(plan, frozenset(cautions))


def save_import(conn: sqlite3.Connection, data: ImportData, confirmed: ImportReview | None = None) -> ImportPlan:
    """計測値と取り込みの記録を保存する。失敗したら何も変えない。

    変更の内容は、保存と同じトランザクションの中で計算し直す。確認してから保存するまでの間に、
    別の取り込みで DB が変わることがあるため。

    Args:
        conn: DB への接続。
        data: 取り込むデータ。
        confirmed: 利用者が確認した内容。省略すると、確認なしで保存する。

    Returns:
        実際に保存した変更の内容。

    Raises:
        InvalidDataError: 区間の長さが、保存済みの計測値と違う場合。
        ReviewChangedError: 計算し直した内容が、確認した内容と違う場合。
    """
    with transaction(conn):
        if confirmed is None:
            plan = plan_import(conn, data)
        else:
            review = review_import(conn, data)
            if review != confirmed:
                raise ReviewChangedError(review)

            plan = review.plan

        source_id = _ensure_source(conn, data)
        import_id = _insert_import(conn, source_id, data, plan)
        conn.executemany(
            """
            INSERT INTO readings (source_id, start_at, generation_wh, consumption_wh, sell_wh, buy_wh, import_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (source_id, to_unix(r.start_at), r.generation_wh, r.consumption_wh, r.sell_wh, r.buy_wh, import_id)
                for r in plan.added
            ),
        )
        conn.executemany(
            """
            UPDATE readings
            SET generation_wh = COALESCE(?, generation_wh),
                consumption_wh = COALESCE(?, consumption_wh),
                sell_wh = COALESCE(?, sell_wh),
                buy_wh = COALESCE(?, buy_wh)
            WHERE source_id = ? AND start_at = ?
            """,
            (
                (r.generation_wh, r.consumption_wh, r.sell_wh, r.buy_wh, source_id, to_unix(r.start_at))
                for r in plan.updated
            ),
        )
        conn.executemany(
            """
            INSERT INTO reading_changes (source_id, start_at, item, old_wh, new_wh, import_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ((source_id, to_unix(c.start_at), c.item, c.old_wh, c.new_wh, import_id) for c in plan.changes),
        )

    logger.info(
        "import saved: rows=%d added=%d changed=%d kept=%d",
        len(data.readings),
        plan.added_rows,
        plan.changed_values,
        plan.kept_values,
    )
    return plan


def _read_stored(conn: sqlite3.Connection, data: ImportData) -> dict[datetime, Reading]:
    if not data.readings:
        return {}

    starts = [reading.start_at for reading in data.readings]
    # 期間の終わりは含まれないため、最後の区間の始まりより後にする
    stored = read_readings(conn, data.source_kind, min(starts), max(starts) + timedelta(seconds=1))
    return {reading.start_at: reading for reading in stored}


def _compare(before: Reading, after: Reading) -> tuple[list[ValueChange], int]:
    """保存済みの値と比べ、変わる値と、空欄のため残す値の数を返す。"""
    changes: list[ValueChange] = []
    kept_values = 0
    for item in Item:
        old_wh, new_wh = before.energy(item), after.energy(item)
        if new_wh is None:
            kept_values += old_wh is not None
        elif new_wh != old_wh:
            changes.append(ValueChange(before.start_at, item, old_wh, new_wh))

    return changes, kept_values


def _has_readings(conn: sqlite3.Connection, source: Source) -> bool:
    return conn.execute("SELECT 1 FROM readings WHERE source_id = ? LIMIT 1", (source.id,)).fetchone() is not None


def _ensure_source(conn: sqlite3.Connection, data: ImportData) -> int | None:
    """計測元がなければ作り、ID を返す。区間の長さは `plan_import` で確認済みとする。"""
    source = find_source(conn, data.source_kind)
    if source is not None:
        # 0 件の取り込みで作った計測元では、最初の計測値に合わせて区間の長さが変わることがある
        conn.execute("UPDATE sources SET interval_minutes = ? WHERE id = ?", (data.interval_minutes, source.id))
        return source.id

    return conn.execute(
        "INSERT INTO sources (name, kind, interval_minutes) VALUES (?, ?, ?)",
        (SOURCE_LABELS[data.source_kind], data.source_kind, data.interval_minutes),
    ).lastrowid


def _insert_import(conn: sqlite3.Connection, source_id: int | None, data: ImportData, plan: ImportPlan) -> int | None:
    return conn.execute(
        """
        INSERT INTO imports (
            source_id, format, file_name, file_sha256, file_modified_at, imported_at,
            row_count, added_rows, changed_values, kept_values
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            data.format,
            data.file_name,
            data.file_sha256,
            None if data.file_modified_at is None else to_unix(data.file_modified_at),
            to_unix(datetime.now(UTC)),
            len(data.readings),
            plan.added_rows,
            plan.changed_values,
            plan.kept_values,
        ),
    ).lastrowid
