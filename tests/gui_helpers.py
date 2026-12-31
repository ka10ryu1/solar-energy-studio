"""画面のテストで共有する、架空の集計元と表示内容を作る関数。"""

from collections.abc import Collection
from datetime import timedelta

from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span
from solar_energy_studio.analytics.totals import EnergyData
from solar_energy_studio.gui.scope import resolve_scope
from solar_energy_studio.gui.selection import ITEMS, Shown
from solar_energy_studio.gui.settings import Settings
from solar_energy_studio.gui.view import DashboardView, build_view
from solar_energy_studio.models import EnergyItem, Reading, Wh

ALL_SHOWN = Shown(frozenset(ITEMS), frozenset({7, 30, 90}))


def steady(
    period: Period, generation: int | None = 300, consumption: int | None = 500, sell: int = 100, buy: int = 400
) -> list[Reading]:
    """期間のすべての 1 時間に、同じ値を入れた計測値を返す。既定の値では、毎時 100 Wh の充電になる。"""
    values = (*(None if value is None else Wh(value) for value in (generation, consumption)), Wh(sell), Wh(buy))
    count = (period.end - period.start) // timedelta(hours=1)
    return [Reading(period.start + timedelta(hours=i), *values) for i in range(count)]


def view_of(
    data: EnergyData, span: Span = Span.MONTH, base: ComparisonBase = ComparisonBase.PREVIOUS_YEAR
) -> DashboardView:
    """長さに合う集計単位で、直近の期間を集計する。"""
    assert data.period is not None
    scope = resolve_scope(data.period, Settings(span=span, base=base))
    return build_view(data, scope.period, scope.unit, scope.base)


def shown(*items: EnergyItem, windows: Collection[int] = ()) -> Shown:
    return Shown(frozenset(items), frozenset(windows))
