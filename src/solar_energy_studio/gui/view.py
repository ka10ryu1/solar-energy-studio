"""画面 1 回分の表示に使う集計結果をまとめる。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from solar_energy_studio.analytics.metrics import (
    MovingAverage,
    PeriodComparison,
    available_windows,
    compare,
    moving_average,
)
from solar_energy_studio.analytics.periods import (
    ComparisonBase,
    Period,
    Span,
    Unit,
    available_comparisons,
    recent_period,
)
from solar_energy_studio.analytics.totals import EnergyData, EnergyTotal, aggregate
from solar_energy_studio.models import EnergyItem, EstimatedItem, Item

DEFAULT_SPAN = Span.MONTH
DEFAULT_BASE = ComparisonBase.PREVIOUS_YEAR

# 幅の狭いスマートフォンでも棒を見分けられ、7・30・90 日の移動平均をすべて使える単位にする
UNITS = {Span.WEEK: Unit.DAY, Span.MONTH: Unit.DAY, Span.YEAR: Unit.WEEK}

ITEMS: tuple[EnergyItem, ...] = (*Item, *EstimatedItem)
AVERAGED_ITEMS = (Item.GENERATION, Item.CONSUMPTION)


@dataclass(frozen=True, slots=True)
class DashboardView:
    """選択した期間の集計結果。

    Attributes:
        period: 選択期間。
        unit: 集計単位。
        base: 比較対象。
        bases: この期間で選べる比較対象。
        comparison: 発電量の比較。
        totals: 計測値の項目ごとの、選択期間の合計。
        series: 項目ごとの、集計単位ごとの合計。どの項目も同じ長さで、同じ順に並ぶ。
        averages: 項目と日数ごとの移動平均。`series` と同じ順に並ぶ。
    """

    period: Period
    unit: Unit
    base: ComparisonBase
    bases: tuple[ComparisonBase, ...]
    comparison: PeriodComparison
    totals: Mapping[Item, EnergyTotal]
    series: Mapping[EnergyItem, Sequence[EnergyTotal]]
    averages: Mapping[tuple[Item, int], Sequence[MovingAverage]]

    @property
    def unit_periods(self) -> list[Period]:
        """集計単位ごとの期間。"""
        return [total.period for total in self.series[Item.GENERATION]]


def build_view(data: EnergyData, span: Span, base: ComparisonBase) -> DashboardView | None:
    """選択した期間を集計する。データが 1 つもなければ None を返す。

    比較対象がこの期間で使えない場合は、前年同期と比べる。
    """
    if data.period is None:
        return None

    period, unit = recent_period(data.period.end, span), UNITS[span]
    bases = available_comparisons(period)
    selected_base = base if base in bases else DEFAULT_BASE
    return DashboardView(
        period,
        unit,
        selected_base,
        bases,
        compare(data, Item.GENERATION, period, selected_base),
        {item: data.total(item, period) for item in Item},
        {item: aggregate(data, item, unit, period) for item in ITEMS},
        {
            (item, days): moving_average(data, item, unit, period, days)
            for item in AVERAGED_ITEMS
            for days in available_windows(unit)
        },
    )
