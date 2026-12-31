"""画面に出す名前と、値・期間の書式。グラフと数値一覧で同じ文字列になるよう、値はここの関数で文字にする。"""

import math
from datetime import datetime, time, timedelta

from solar_energy_studio.analytics.metrics import MovingAverage
from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span, Unit
from solar_energy_studio.analytics.totals import EnergyTotal
from solar_energy_studio.models import EnergyItem, EstimatedItem, Item, MeanWh, Wh, to_kwh

ITEM_LABELS: dict[EnergyItem, str] = {
    Item.GENERATION: "発電",
    Item.CONSUMPTION: "消費",
    Item.SELL: "売電",
    Item.BUY: "買電",
    EstimatedItem.CHARGE: "充電（推計）",
    EstimatedItem.DISCHARGE: "放電（推計）",
}
SPAN_LABELS = {Span.WEEK: "1週間", Span.MONTH: "1か月", Span.YEAR: "1年"}
BASE_LABELS = {
    ComparisonBase.PREVIOUS_DAY: "前日",
    ComparisonBase.PREVIOUS_WEEK: "前週",
    ComparisonBase.PREVIOUS_MONTH: "前月",
    ComparisonBase.PREVIOUS_YEAR: "前年同期",
}
UNIT_LABELS = {
    Unit.HOUR: "1時間ごと",
    Unit.DAY: "1日ごと",
    Unit.WEEK: "1週間ごと",
    Unit.MONTH: "1か月ごと",
    Unit.YEAR: "1年ごと",
}

NOT_COMPUTABLE = "算出不能"

_DAY = timedelta(days=1)
_HOUR = timedelta(hours=1)
_WEEKDAYS = "月火水木金土日"


def average_label(days: int) -> str:
    """移動平均の名前を返す。"""
    return f"{days}日平均"


def average_name(item: EnergyItem, days: int) -> str:
    """項目を付けた移動平均の名前を返す。"""
    return f"{ITEM_LABELS[item]} {average_label(days)}"


def format_kwh(energy_wh: Wh | MeanWh) -> str:
    """電力量を、小数 2 桁の kWh で返す。ちょうど 0 のときだけ「0」とし、丸めて 0.00 になる値と区別する。"""
    return "0" if energy_wh == 0 else f"{to_kwh(energy_wh):,.2f}"


def format_total(total: EnergyTotal, unit: str = "") -> str:
    """合計に単位を付けて返す。値がなければ理由だけを返し、一部が欠けていれば揃っている時間を添える。"""
    if total.total_wh is None:
        return missing_label(total)

    text = f"{format_kwh(total.total_wh)}{unit}"
    return text if is_complete(total) else f"{text}（{_format_hours(total)}）"


def format_average(average: MovingAverage, unit: str = "") -> str:
    """移動平均に単位を付けて返す。求めるのに使った期間（窓）に欠損があれば、窓の充足率を添える。"""
    if average.mean_wh is None:
        return NOT_COMPUTABLE

    text = f"{format_kwh(average.mean_wh)}{unit}"
    return text if average.coverage == 1 else f"{text}（{format_coverage(average)}）"


def is_complete(total: EnergyTotal) -> bool:
    """期間のすべての区間に値があるか。"""
    return total.valued_intervals == total.all_intervals


def missing_label(total: EnergyTotal) -> str:
    """値が 1 つもない合計の、理由を表す言葉を返す。"""
    if total.available_intervals == 0:
        return "データなし"

    return NOT_COMPUTABLE if isinstance(total.item, EstimatedItem) else "欠損"


def coverage_note(total: EnergyTotal) -> str | None:
    """データが揃っている割合を返す。すべて揃っていれば None を返す。"""
    if is_complete(total):
        return None

    return f"データは {_format_hours(total)}（{format_coverage(total)}）"


def format_coverage(result: EnergyTotal | MovingAverage) -> str:
    """充足率を返す。揃っていないのに「100.0%」と見えないよう、切り捨てる。"""
    return f"{math.floor(result.coverage * 1000) / 10:.1f}%"


def format_length(period: Period) -> str:
    """期間の長さを返す。"""
    days, rest = divmod(period.end - period.start, _DAY)
    hours = f"{rest / _HOUR:g}時間"
    if not rest:
        return f"{days}日間"

    return f"{days}日と{hours}" if days else hours


def format_period(period: Period) -> str:
    """期間を、始まりから最後の日までの形で返す。日の途中で終わる場合は、時刻を付ける。"""
    start = _format_date(period.start)
    if period.end.time() != time():
        return f"{start}〜{_format_date(period.end)} {period.end:%H:%M}"

    last_day = period.end - _DAY
    if last_day <= period.start:
        return start

    end = _format_date(last_day) if last_day.year != period.start.year else f"{last_day.month}/{last_day.day}"
    return f"{start}〜{end}"


def format_unit_period(period: Period, unit: Unit) -> str:
    """集計単位 1 つの期間を返す。1 日なら曜日を付ける。"""
    if unit is Unit.DAY:
        return f"{_format_date(period.start)}（{_WEEKDAYS[period.start.weekday()]}）"

    return format_period(period)


def _format_date(value: datetime) -> str:
    return f"{value.year}/{value.month}/{value.day}"


def _format_hours(total: EnergyTotal) -> str:
    interval = (total.period.end - total.period.start) / total.all_intervals
    valued, whole = (count * interval / _HOUR for count in (total.valued_intervals, total.all_intervals))
    return f"{valued:,g}/{whole:,g}時間"
