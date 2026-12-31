"""数値一覧の列と行を作る。"""

from typing import Any

from solar_energy_studio.gui.selection import Shown
from solar_energy_studio.gui.text import (
    ITEM_LABELS,
    average_name,
    format_average,
    format_total,
    format_unit_period,
)
from solar_energy_studio.gui.view import DashboardView
from solar_energy_studio.gui.zoom import Bars

PERIOD_COLUMN = "period"


def build_table(
    view: DashboardView, shown: Shown, bars: Bars | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """表示する項目だけの列と行を、グラフと同じ値・同じ順で返す。

    Args:
        view: 集計結果。
        shown: 表示する項目。
        bars: グラフに表示中の棒。省略時は、選択期間のすべて。
    """
    first, last = bars or (0, len(view.unit_periods) - 1)
    rows = slice(first, last + 1)
    labels = [format_unit_period(period, view.unit) for period in view.unit_periods[rows]]
    columns = [_column(PERIOD_COLUMN, "期間", "left")]
    values = {PERIOD_COLUMN: labels}
    for item, totals in view.series.items():
        if shown.has(item):
            columns.append(_column(item, ITEM_LABELS[item], "right"))
            values[item] = [format_total(total) for total in totals[rows]]

    for (item, days), averages in view.averages.items():
        if shown.has_average(item, days):
            name = f"{item}_{days}"
            columns.append(_column(name, average_name(item, days), "right"))
            values[name] = [format_average(average) for average in averages[rows]]

    names = list(values)
    return columns, [dict(zip(names, row, strict=True)) for row in zip(*values.values(), strict=True)]


def _column(name: str, label: str, align: str) -> dict[str, Any]:
    return {"name": name, "label": label, "field": name, "align": align}
