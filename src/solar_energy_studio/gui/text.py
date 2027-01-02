"""画面に出す名前と、値・期間の書式。グラフと数値一覧で同じ文字列になるよう、値はここの関数で文字にする。"""

import math
from collections.abc import Mapping
from datetime import datetime, time, timedelta

from solar_energy_studio.analytics.metrics import MovingAverage, available_windows
from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span, Unit
from solar_energy_studio.analytics.totals import EnergyTotal
from solar_energy_studio.gui.scope import MAX_BARS, UnitProblem
from solar_energy_studio.models import EnergyItem, EstimatedItem, Item, MeanWh, Wh, to_kwh

ITEM_LABELS: dict[EnergyItem, str] = {
    Item.GENERATION: "発電",
    Item.CONSUMPTION: "消費",
    Item.SELL: "売電",
    Item.BUY: "買電",
    EstimatedItem.CHARGE: "充電（推計）",
    EstimatedItem.DISCHARGE: "放電（推計）",
}
SPAN_LABELS = {
    Span.DAY: "1日",
    Span.WEEK: "1週間",
    Span.MONTH: "1か月",
    Span.THREE_MONTHS: "3か月",
    Span.SIX_MONTHS: "6か月",
    Span.YEAR: "1年",
    Span.ALL: "全期間",
    Span.CUSTOM: "任意",
}
BASE_LABELS = {
    ComparisonBase.PREVIOUS_DAY: "前日",
    ComparisonBase.PREVIOUS_WEEK: "前週",
    ComparisonBase.PREVIOUS_MONTH: "前月",
    ComparisonBase.PREVIOUS_YEAR: "前年同期",
}
UNIT_NAMES = {Unit.HOUR: "時間", Unit.DAY: "日", Unit.WEEK: "週", Unit.MONTH: "月", Unit.YEAR: "年"}
UNIT_LABELS = {
    Unit.HOUR: "1時間ごと",
    Unit.DAY: "1日ごと",
    Unit.WEEK: "1週間ごと",
    Unit.MONTH: "1か月ごと",
    Unit.YEAR: "1年ごと",
}

NOT_COMPUTABLE = "算出不能"

_PROBLEM_REASONS = {
    UnitProblem.TOO_MANY_BARS: f"棒が多すぎる（上限 {MAX_BARS:,} 本）",
    UnitProblem.TOO_LONG: "期間と同じか、期間より長い",
}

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


def hours_note(total: EnergyTotal) -> str | None:
    """データがある時間を返す。すべて揃っていれば None を返す。"""
    return None if is_complete(total) else f"データは {_format_hours(total)}"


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


def format_hours_period(period: Period) -> str:
    """1 時間ごとの棒の範囲を返す。日の途中で始まるか終わる場合は、両端に時刻を付ける。"""
    start, end = period.start, period.end
    if start.time() == end.time() == time():
        return format_period(period)

    # 日の終わりは、次の日の 0:00 ではなく 24:00 と書く
    last_day = end if end.time() != time() else end - _DAY
    end_time = f"{end:%H:%M}" if last_day is end else "24:00"
    if last_day.date() == start.date():
        return f"{_format_date(start)} {start:%H:%M}〜{end_time}"

    end_date = _format_date(last_day) if last_day.year != start.year else f"{last_day.month}/{last_day.day}"
    return f"{_format_date(start)} {start:%H:%M}〜{end_date} {end_time}"


def format_unit_period(period: Period, unit: Unit) -> str:
    """集計単位 1 つの期間を返す。1 日と 1 時間なら曜日を付ける。"""
    start = period.start
    day = f"{_format_date(start)}（{_WEEKDAYS[start.weekday()]}）"
    match unit:
        case Unit.HOUR:
            return f"{day}{start:%H:%M}〜{start.hour + 1:02}:00"
        case Unit.DAY:
            return day
        case Unit.WEEK:
            return format_period(period)
        case Unit.MONTH:
            return f"{start.year}年{start.month}月"
        case Unit.YEAR:
            return f"{start.year}年"


def shorten_unit_period(period: Period, unit: Unit) -> str:
    """集計単位 1 つの期間を、狭い画面のために 2 行で返す。別の年と区別できるよう、必ず年を書く。"""
    start = period.start
    weekday = _WEEKDAYS[start.weekday()]
    match unit:
        case Unit.HOUR:
            return f"{_format_date(start)}\n{weekday} {start:%H:%M}〜"
        case Unit.DAY:
            return f"{start.year}年\n{start.month}/{start.day} {weekday}"
        case Unit.WEEK:
            first, _, last = format_period(period).partition("〜")
            return f"{first}\n〜{last}" if last else first
        case Unit.MONTH:
            return f"{start.year}年\n{start.month}月"
        case Unit.YEAR:
            return f"{start.year}年"


def describe_unit_problems(problems: Mapping[Unit, UnitProblem]) -> str | None:
    """集計単位を選べない理由を返す。すべて選べるなら None を返す。"""
    reasons = [
        f"{'・'.join(UNIT_NAMES[unit] for unit in units)}は{reason}ため"
        for problem, reason in _PROBLEM_REASONS.items()
        if (units := [unit for unit, found in problems.items() if found is problem])
    ]
    return f"{'、'.join(reasons)}、選べません" if reasons else None


def describe_missing_windows(unit: Unit) -> str | None:
    """集計単位で使えない移動平均の説明を返す。すべて使えるなら None を返す。"""
    missing = [average_label(days) for days in available_windows(Unit.HOUR) if days not in available_windows(unit)]
    return f"{'・'.join(missing)}は、{UNIT_LABELS[unit]}の表示では使えません" if missing else None


def _format_date(value: datetime) -> str:
    return f"{value.year}/{value.month}/{value.day}"


def _format_hours(total: EnergyTotal) -> str:
    interval = (total.period.end - total.period.start) / total.all_intervals
    valued, whole = (count * interval / _HOUR for count in (total.valued_intervals, total.all_intervals))
    return f"{valued:,g}/{whole:,g}時間"
