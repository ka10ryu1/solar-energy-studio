"""集計のテストで共有する、架空の計測値と期間を作る関数。"""

from datetime import timedelta

from storage_helpers import jst

from solar_energy_studio.analytics.periods import Period
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.models import Reading, Wh


def day(text: str) -> Period:
    start = jst(f"{text} 00:00")
    return Period(start, start + timedelta(days=1))


def days(first: str, last: str) -> Period:
    """first から last まで（last の日を含む）の期間を返す。"""
    return Period(day(first).start, day(last).end)


def hours(start: str, end: str) -> Period:
    return Period(jst(start), jst(end))


def constant(period: Period, wh: int | None) -> list[Reading]:
    """期間のすべての 1 時間に、同じ発電量を入れた計測値を返す。"""
    count = (period.end - period.start) // timedelta(hours=1)
    value = None if wh is None else Wh(wh)
    return [Reading(period.start + timedelta(hours=i), value, Wh(0), Wh(0), Wh(0)) for i in range(count)]


def data(*readings: list[Reading], interval_minutes: int = 60) -> EnergyData:
    return EnergyData([reading for part in readings for reading in part], interval_minutes)
