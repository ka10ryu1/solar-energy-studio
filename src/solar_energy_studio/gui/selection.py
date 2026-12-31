"""グラフと数値一覧で共通の、表示する項目の選択。"""

from dataclasses import dataclass

from solar_energy_studio.models import EnergyItem, EstimatedItem, Item

ITEMS: tuple[EnergyItem, ...] = (*Item, *EstimatedItem)


@dataclass(frozen=True, slots=True)
class Shown:
    """表示する項目。

    Attributes:
        items: 電力量の項目。
        windows: 移動平均の日数。
    """

    items: frozenset[EnergyItem]
    windows: frozenset[int]

    def has(self, item: EnergyItem) -> bool:
        """項目を表示するか。"""
        return item in self.items

    def has_average(self, item: EnergyItem, days: int) -> bool:
        """項目の移動平均を表示するか。元の項目を隠している間は、移動平均も隠す。"""
        return self.has(item) and days in self.windows
