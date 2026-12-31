"""集計単位の区切りと、比較する期間の決め方。暦の境目は、すべて日本時間で決める。"""

from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from solar_energy_studio.models import JST, is_aware

_DAY = timedelta(days=1)


class Unit(StrEnum):
    """集計単位。週は月曜に始まる。"""

    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


class ComparisonBase(StrEnum):
    """比較対象の期間の選び方。"""

    PREVIOUS_DAY = "previous_day"
    PREVIOUS_WEEK = "previous_week"
    PREVIOUS_MONTH = "previous_month"
    PREVIOUS_YEAR = "previous_year"


class Span(StrEnum):
    """データの終わりからさかのぼる期間の長さ。"""

    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


@dataclass(frozen=True, slots=True)
class Period:
    """期間。始まりを含み、終わりを含まない。日時は日本時間にそろえる。

    Raises:
        ValueError: 日時にタイムゾーンがない場合や、終わりが始まりより後でない場合。
    """

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if not (is_aware(self.start) and is_aware(self.end)):
            raise ValueError("期間は、タイムゾーンのある日時で指定してください")

        if self.end <= self.start:
            raise ValueError("期間の終わりは、始まりより後にしてください")

        object.__setattr__(self, "start", self.start.astimezone(JST))
        object.__setattr__(self, "end", self.end.astimezone(JST))


def recent_period(data_end: datetime, span: Span) -> Period:
    """最後のデータがある日までの、直近の期間を日単位で返す。

    1 か月と 1 年は、最後の日と同じ日付の翌日から始める（6/15 までなら 5/16〜6/15、3/31 までなら 3/1〜3/31）。
    こうすると、どの日で終わっても、前月・前年同期の期間と重ならない。

    Args:
        data_end: データの終わり（この時刻を含まない）。
        span: 期間の長さ。
    """
    last_day = _unit_start(data_end.astimezone(JST) - timedelta(microseconds=1), Unit.DAY)
    match span:
        case Span.WEEK:
            start = last_day - 6 * _DAY
        case Span.MONTH:
            start = _months_before(last_day, 1) + _DAY
        case Span.YEAR:
            start = _months_before(last_day, 12) + _DAY

    return Period(start, last_day + _DAY)


def split_by_unit(period: Period, unit: Unit) -> Iterator[Period]:
    """期間に重なる集計単位を、時刻の順に返す。両端の単位も切り取らず、暦の上での全体を返す。"""
    start = _unit_start(period.start, unit)
    while start < period.end:
        end = _next_unit_start(start, unit)
        yield Period(start, end)
        start = end


def available_comparisons(period: Period) -> tuple[ComparisonBase, ...]:
    """期間に使える比較対象を返す。比較元が選択期間と重なるもの（3 か月間の前月比など）は除く。"""
    return tuple(base for base in ComparisonBase if comparison_periods(period, base)[1].end <= period.start)


def comparison_periods(
    selected: Period, base: ComparisonBase, data_end: datetime | None = None
) -> tuple[Period, Period]:
    """比べる 2 つの期間を返す。

    選択期間の途中でデータが終わっている場合は、選択期間をデータの終わりまでに縮め、比較元も同じところまでにする。

    Args:
        selected: 選択期間。
        base: 比較対象の選び方。
        data_end: データの終わり（この時刻を含まない）。省略時と、選択期間より前の場合は、選択期間を縮めない。

    Returns:
        選択期間（縮めた場合はその期間）と、比較元の期間。
    """
    is_cut = data_end is not None and selected.start < data_end < selected.end
    current = Period(selected.start, data_end) if data_end is not None and is_cut else selected
    match base:
        case ComparisonBase.PREVIOUS_DAY:
            return current, Period(current.start - _DAY, current.end - _DAY)
        case ComparisonBase.PREVIOUS_WEEK:
            return current, Period(current.start - 7 * _DAY, current.end - 7 * _DAY)
        case ComparisonBase.PREVIOUS_MONTH:
            months = 1
        case ComparisonBase.PREVIOUS_YEAR:
            months = 12

    start = _months_before(current.start, months)
    if not is_cut and _is_month_start(current.start) and _is_month_start(current.end):
        # 終わった月どうしは、長さが違っても月の全体を比べる
        return current, Period(start, _months_before(current.end, months))

    return current, Period(start, _comparison_end(current, start, months))


def _comparison_end(current: Period, start: datetime, months: int) -> datetime:
    # 終わりは期間に含まれないため、最後に含まれる日を基準にする
    last_day = _unit_start(current.end - timedelta(microseconds=1), Unit.DAY)
    if current.start >= last_day:
        # 1 日の中の期間は、比較元の日の同じ時刻と比べる
        return start + (current.end - current.start)

    base_day = _months_before(last_day, months)
    if base_day.day != last_day.day:
        # 同じ日がない月は、月末までとする
        return base_day + _DAY

    return base_day + (current.end - last_day)


def _months_before(value: datetime, months: int) -> datetime:
    """指定した月数だけ前の、同じ日・同じ時刻を返す。同じ日がなければ、その月の末日にする。"""
    year, month_index = divmod(value.year * 12 + value.month - 1 - months, 12)
    month = month_index + 1
    return value.replace(year=year, month=month, day=min(value.day, monthrange(year, month)[1]))


def _is_month_start(value: datetime) -> bool:
    return value == _unit_start(value, Unit.MONTH)


def _unit_start(value: datetime, unit: Unit) -> datetime:
    if unit is Unit.HOUR:
        return value.replace(minute=0, second=0, microsecond=0)

    midnight = value.replace(hour=0, minute=0, second=0, microsecond=0)
    match unit:
        case Unit.DAY:
            return midnight
        case Unit.WEEK:
            return midnight - midnight.weekday() * _DAY
        case Unit.MONTH:
            return midnight.replace(day=1)
        case Unit.YEAR:
            return midnight.replace(month=1, day=1)


def _next_unit_start(start: datetime, unit: Unit) -> datetime:
    match unit:
        case Unit.HOUR:
            return start + timedelta(hours=1)
        case Unit.DAY:
            return start + _DAY
        case Unit.WEEK:
            return start + 7 * _DAY
        case Unit.MONTH:
            # 1 日から 31 日後は、必ず翌月になる
            return (start + 31 * _DAY).replace(day=1)
        case Unit.YEAR:
            return start.replace(year=start.year + 1)
