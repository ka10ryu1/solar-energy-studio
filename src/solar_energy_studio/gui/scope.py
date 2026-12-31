"""設定とデータの範囲から、表示する期間・集計単位・比較対象を決める。"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

from solar_energy_studio.analytics.periods import (
    LONGEST_UNIT,
    ComparisonBase,
    Period,
    Span,
    Unit,
    available_comparisons,
    recent_period,
    shift_period,
    whole_days,
)
from solar_energy_studio.gui.settings import Settings

# 1 つのチャートに並べる棒の数の上限。10 年分を 1 日ごとに並べた 3653 本が収まり、
# これより多いと描画の待ち時間が目立つ。根拠の測定は docs/architecture.md にある
MAX_BARS = 4000
# 棒の位置に「0」の文字を書くのは、見えている棒がこの数までのとき。これより多いと、狭い画面では文字が
# 帯のようにつながって読めない。数千本では、拡大・縮小のたびの描画も 2 倍以上遅くなる
MAX_LABELED_BARS = 100

_DAY = timedelta(days=1)


class UnitProblem(Enum):
    """集計単位を選べない理由。"""

    TOO_MANY_BARS = "too_many_bars"
    TOO_LONG = "too_long"


@dataclass(frozen=True, slots=True)
class Scope:
    """表示する範囲。

    Attributes:
        period: 選択期間。
        unit: 集計単位。
        base: 比較対象。使えるものがなければ None。
        unit_problems: 選べない集計単位と、その理由。
        bases: この期間で選べる比較対象。
        can_go_back: 1 つ前の期間へ移れるか。
        can_go_forward: 1 つ後の期間へ移れるか。
    """

    period: Period
    unit: Unit
    base: ComparisonBase | None
    unit_problems: Mapping[Unit, UnitProblem]
    bases: tuple[ComparisonBase, ...]
    can_go_back: bool
    can_go_forward: bool


def resolve_scope(data_period: Period, settings: Settings, steps_back: int = 0) -> Scope:
    """表示する範囲を決める。選んだ単位や比較対象が今の期間で使えなければ、使えるもので代える。

    Args:
        data_period: データの範囲。
        settings: 表示設定。
        steps_back: 選んだ期間から、いくつ前の期間へ移ったか。
    """
    period = _select_period(data_period, settings, steps_back)
    problems = find_unit_problems(period)
    unit = settings.units.get(settings.span)
    if unit is None or unit in problems:
        unit = recommend_unit(period)

    bases = available_comparisons(period)
    # 前年同期は、比較元が最も離れている。使えるものが 1 つでもあれば、必ず含まれる
    fallback = ComparisonBase.PREVIOUS_YEAR if bases else None
    return Scope(
        period,
        unit,
        settings.base if settings.base in bases else fallback,
        problems,
        bases,
        # 全期間はデータの範囲を含むため、どちらへも移れない
        data_period.start < period.start,
        period.end < data_period.end,
    )


def recommend_unit(period: Period) -> Unit:
    """期間の長さに合う集計単位を返す。必ず選べる単位になる。"""
    length = period.end - period.start
    if length <= _DAY:
        return Unit.HOUR

    if length <= LONGEST_UNIT[Unit.MONTH]:
        return Unit.DAY

    return Unit.WEEK if length <= LONGEST_UNIT[Unit.YEAR] else Unit.MONTH


def find_unit_problems(period: Period) -> dict[Unit, UnitProblem]:
    """選べない集計単位と理由を返す。期間の選び方ではなく、長さだけで決める。"""
    length = period.end - period.start
    problems: dict[Unit, UnitProblem] = {}
    for unit, longest in LONGEST_UNIT.items():
        if length <= longest and unit is not Unit.HOUR:
            problems[unit] = UnitProblem.TOO_LONG
        elif count_bars(period, unit) > MAX_BARS:
            problems[unit] = UnitProblem.TOO_MANY_BARS

    return problems


def count_bars(period: Period, unit: Unit) -> float:
    """期間に並ぶ棒の数を、時刻の並びを作らずに求める。時間と日では正確な数、ほかは少なめの目安になる。"""
    return (period.end - period.start) / LONGEST_UNIT[unit]


def _select_period(data_period: Period, settings: Settings, steps_back: int) -> Period:
    if settings.span is Span.ALL:
        return whole_days(data_period)

    if settings.span is Span.CUSTOM and settings.custom is not None:
        return shift_period(settings.custom, steps_back)

    return recent_period(data_period.end, settings.span, steps_back)
