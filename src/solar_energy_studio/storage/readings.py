"""保存した計測値と、その取得元・修正の履歴を読み出す。"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from solar_energy_studio.models import JST, Item, Reading, SourceKind, ValueChange, is_aware

_EPOCH = datetime(1970, 1, 1, 9, tzinfo=JST)


@dataclass(frozen=True, slots=True)
class Source:
    """計測元。ファイルの形式ではなく、計測している設備を表す。"""

    id: int
    name: str
    kind: SourceKind
    interval_minutes: int


@dataclass(frozen=True, slots=True)
class ImportRecord:
    """取り込み 1 回ごとの記録。ファイル以外から取り込んだ場合、ファイルの項目は None になる。"""

    id: int
    format: str
    file_name: str | None
    file_sha256: str | None
    file_modified_at: datetime | None
    imported_at: datetime
    row_count: int
    added_rows: int
    changed_values: int
    kept_values: int


@dataclass(frozen=True, slots=True)
class StoredReading(Reading):
    """保存済みの計測値。import_id は、行を最初に加えた取り込みを表す。"""

    import_id: int


@dataclass(frozen=True, slots=True)
class StoredChange(ValueChange):
    """修正の履歴。import_id は、値を変えた取り込みを表す。"""

    import_id: int


def find_source(conn: sqlite3.Connection, kind: SourceKind) -> Source | None:
    """計測元を返す。まだ取り込んでいなければ None を返す。"""
    row = conn.execute("SELECT id, name, kind, interval_minutes FROM sources WHERE kind = ?", (kind,)).fetchone()
    if row is None:
        return None

    source_id, name, stored_kind, interval_minutes = row
    return Source(source_id, name, SourceKind(stored_kind), interval_minutes)


def read_readings(conn: sqlite3.Connection, kind: SourceKind, start: datetime, end: datetime) -> list[StoredReading]:
    """区間の始まりが期間に含まれる計測値を、時刻の順に返す。

    行がない区間も欠損だが、結果には含めない。

    Args:
        conn: DB への接続。
        kind: 計測元の種類。
        start: 期間の始まり（この時刻を含む）。
        end: 期間の終わり（この時刻を含まない）。

    Returns:
        計測値。時刻は日本時間で、欠損は None。

    Raises:
        ValueError: 期間の時刻にタイムゾーンがない場合や、終わりが始まりより前の場合。
    """
    rows = conn.execute(
        """
        SELECT start_at, generation_wh, consumption_wh, sell_wh, buy_wh, import_id
        FROM readings
        WHERE source_id = (SELECT id FROM sources WHERE kind = ?) AND start_at >= ? AND start_at < ?
        ORDER BY start_at
        """,
        (kind, *_period_bounds(start, end)),
    )
    return [StoredReading(from_unix(start_at), *values) for start_at, *values in rows]


def read_changes(conn: sqlite3.Connection, kind: SourceKind, start: datetime, end: datetime) -> list[StoredChange]:
    """区間の始まりが期間に含まれる修正の履歴を、変更した順に返す。引数と例外は `read_readings` と同じ。"""
    rows = conn.execute(
        """
        SELECT start_at, item, old_wh, new_wh, import_id
        FROM reading_changes
        WHERE source_id = (SELECT id FROM sources WHERE kind = ?) AND start_at >= ? AND start_at < ?
        ORDER BY id
        """,
        (kind, *_period_bounds(start, end)),
    )
    return [StoredChange(from_unix(start_at), Item(item), *values) for start_at, item, *values in rows]


def list_imports(conn: sqlite3.Connection, kind: SourceKind) -> list[ImportRecord]:
    """計測元に取り込んだ記録を、取り込んだ順に返す。"""
    rows = conn.execute(
        """
        SELECT id, format, file_name, file_sha256, file_modified_at, imported_at,
            row_count, added_rows, changed_values, kept_values
        FROM imports
        WHERE source_id = (SELECT id FROM sources WHERE kind = ?)
        ORDER BY id
        """,
        (kind,),
    )
    return [
        ImportRecord(
            import_id,
            format_name,
            file_name,
            file_sha256,
            None if modified_at is None else from_unix(modified_at),
            from_unix(imported_at),
            *counts,
        )
        for import_id, format_name, file_name, file_sha256, modified_at, imported_at, *counts in rows
    ]


def to_unix(value: datetime) -> int:
    """日時を、DB に保存する UTC の Unix 秒に変換する。1 秒未満は切り捨てる。"""
    return (value - _EPOCH) // timedelta(seconds=1)


def from_unix(seconds: int) -> datetime:
    """DB の Unix 秒を、日本時間の日時に変換する。"""
    return _EPOCH + timedelta(seconds=seconds)


def _period_bounds(start: datetime, end: datetime) -> tuple[float, float]:
    if not (is_aware(start) and is_aware(end)):
        raise ValueError("期間は、タイムゾーンのある日時で指定してください")

    if end < start:
        raise ValueError("期間の終わりが、始まりより前になっています")

    # 1 秒未満を切り捨てると、終わりの直前に始まる区間が漏れるため、小数のまま比べる
    return start.timestamp(), end.timestamp()
