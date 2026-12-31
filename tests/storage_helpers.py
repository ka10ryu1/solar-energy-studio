"""保存層のテストで共有する、架空の計測値を作る関数。"""

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from solar_energy_studio.models import Reading, SourceKind, Wh
from solar_energy_studio.storage.imports import ImportData

type Row = tuple[str, int | None, int | None, int | None, int | None]


def jst(text: str) -> datetime:
    return datetime.strptime(text, "%Y/%m/%d %H:%M").replace(tzinfo=timezone(timedelta(hours=9)))


def reading(row: Row) -> Reading:
    start_at, *values = row
    return Reading(jst(start_at), *(None if value is None else Wh(value) for value in values))


def import_data(*rows: Row, kind: SourceKind = SourceKind.ACTUAL, interval_minutes: int = 60) -> ImportData:
    return ImportData(kind, interval_minutes, "test", tuple(reading(row) for row in rows))


def to_rows(readings: Sequence[Reading]) -> list[Row]:
    return [(f"{r.start_at:%Y/%m/%d %H:%M}", r.generation_wh, r.consumption_wh, r.sell_wh, r.buy_wh) for r in readings]
