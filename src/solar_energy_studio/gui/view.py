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
from solar_energy_studio.analytics.periods import ComparisonBase, Period, Unit
from solar_energy_studio.analytics.totals import EnergyData, EnergyTotal, aggregate
from solar_energy_studio.gui.selection import ITEMS
from solar_energy_studio.models import EnergyItem, Item

AVERAGED_ITEMS = (Item.GENERATION, Item.CONSUMPTION)


@dataclass(frozen=True, slots=True)
class DashboardView:
    """選択した期間の集計結果。

    Attributes:
        period: 選択期間。
        unit: 集計単位。
        comparison: 比較対象と、発電量の比較。使える比較対象がなければ None。
        totals: 計測値の項目ごとの、選択期間の合計。
        series: 項目ごとの、集計単位ごとの合計。どの項目も同じ長さで、同じ順に並ぶ。
        averages: 項目と日数ごとの移動平均。`series` と同じ順に並ぶ。
    """

    period: Period
    unit: Unit
    comparison: tuple[ComparisonBase, PeriodComparison] | None
    totals: Mapping[Item, EnergyTotal]
    series: Mapping[EnergyItem, Sequence[EnergyTotal]]
    averages: Mapping[tuple[Item, int], Sequence[MovingAverage]]

    @property
    def unit_periods(self) -> list[Period]:
        """集計単位ごとの期間。"""
        return [total.period for total in self.series[Item.GENERATION]]


def build_view(data: EnergyData, period: Period, unit: Unit, base: ComparisonBase | None) -> DashboardView:
    """選択した期間を集計する。"""
    return DashboardView(
        period,
        unit,
        None if base is None else (base, compare(data, Item.GENERATION, period, base)),
        total_items(data, period),
        {item: aggregate(data, item, unit, period) for item in ITEMS},
        {
            (item, days): moving_average(data, item, unit, period, days)
            for item in AVERAGED_ITEMS
            for days in available_windows(unit)
        },
    )


def total_items(data: EnergyData, period: Period) -> dict[Item, EnergyTotal]:
    """計測値の項目ごとの、期間の合計を返す。"""
    return {item: data.total(item, period) for item in Item}
