"""期間・集計単位ごとの合計と、データの揃い具合。"""

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import accumulate, pairwise
from operator import attrgetter

from solar_energy_studio.analytics.periods import Period, Unit, split_by_unit
from solar_energy_studio.config import MIN_COVERAGE, NET_CHARGE_TOLERANCE_WH
from solar_energy_studio.models import JST, EnergyItem, EstimatedItem, Item, Reading, Wh


@dataclass(frozen=True, slots=True)
class EnergyTotal:
    """期間の合計と、データの揃い具合。

    値が None の区間も、行がない区間も、値がない区間とする。

    Attributes:
        item: 項目。`EstimatedItem` なら推計値を表す。
        period: 期間。集計単位ごとの合計では、暦の上での単位の全体を表す。
        total_wh: 値がある区間だけの合計。値が 1 つもなければ None。
        valued_intervals: この項目の値がある区間の数。
        available_intervals: 期間のうち、選択期間とデータの範囲の両方に含まれる区間の数。
        all_intervals: 期間の全体の区間の数。
    """

    item: EnergyItem
    period: Period
    total_wh: Wh | None
    valued_intervals: int
    available_intervals: int
    all_intervals: int

    @property
    def coverage(self) -> float:
        """充足率。期間の全体の区間のうち、値がある区間の割合（0〜1）。"""
        return self.valued_intervals / self.all_intervals

    @property
    def is_sufficient(self) -> bool:
        """平均や比較に使えるだけのデータが揃っているか。"""
        return self.coverage >= MIN_COVERAGE

    @property
    def is_partial(self) -> bool:
        """期間の一部が、選択期間かデータの範囲の外にあるか。集計途中の月や、取り込みを始めた月などが当てはまる。"""
        return self.available_intervals < self.all_intervals

    @property
    def missing_intervals(self) -> int:
        """欠損の数。選択期間とデータの範囲の中にあるのに、値がない区間を数える。"""
        return self.available_intervals - self.valued_intervals


class EnergyData:
    """1 つの計測元の計測値を、期間ごとに合計できる形にしたもの。

    データの範囲（`period`）は、渡された計測値から決める。一部の期間だけを渡すと、その外を「まだデータがない」とみなすため、
    計測元のすべての計測値を渡す。

    Attributes:
        interval: 区間の長さ。
        period: データの範囲。4 項目のどれかに値がある、最初の区間から最後の区間まで。値が 1 つもなければ None。
    """

    def __init__(self, readings: Iterable[Reading], interval_minutes: int) -> None:
        """計測値を受け取る。

        Args:
            readings: 計測値。順序は問わない。
            interval_minutes: 計測元の区間の長さ（分）。

        Raises:
            ValueError: 区間の長さが 60 を割り切らない場合や、時刻が区間の長さに合わないか重複している場合。
        """
        if interval_minutes <= 0 or 60 % interval_minutes != 0:
            raise ValueError("区間の長さは、60 を割り切る分数で指定してください")

        self.interval = timedelta(minutes=interval_minutes)
        rows = sorted(readings, key=attrgetter("start_at"))
        self._starts = [row.start_at.astimezone(JST) for row in rows]
        self._check_aligned(*self._starts)
        if any(before == after for before, after in pairwise(self._starts)):
            raise ValueError("同じ時刻の計測値が 2 つ以上あります")

        columns = _columns(rows)
        # 先頭からの累計を持ち、どの長さの期間の合計も、累計の差で求める
        self._total_wh = {item: list(accumulate((v or 0 for v in c), initial=0)) for item, c in columns.items()}
        self._valued = {item: list(accumulate((v is not None for v in c), initial=0)) for item, c in columns.items()}

        valued_starts = [
            start
            for start, *values in zip(self._starts, *(columns[item] for item in Item), strict=True)
            if any(value is not None for value in values)
        ]
        self.period = Period(valued_starts[0], valued_starts[-1] + self.interval) if valued_starts else None

    def total(self, item: EnergyItem, period: Period, selected: Period | None = None) -> EnergyTotal:
        """期間の合計を返す。

        Args:
            item: 項目。
            period: 期間。
            selected: 選択期間。指定すると、`period` のうち選択期間に含まれる区間だけを合計する。

        Returns:
            合計とデータの揃い具合。

        Raises:
            ValueError: 期間の境目が、区間の長さに合わない場合。
        """
        start, end = period.start, period.end
        if selected is not None:
            start = max(start, selected.start)
            # 重ならない場合は、長さが 0 の期間にする
            end = max(start, min(end, selected.end))

        self._check_aligned(period.start, period.end, start, end)
        first, last = bisect_left(self._starts, start), bisect_left(self._starts, end)
        valued = self._valued[item][last] - self._valued[item][first]
        available = timedelta(0)
        if self.period is not None:
            available = max(min(end, self.period.end) - max(start, self.period.start), available)

        return EnergyTotal(
            item,
            period,
            Wh(self._total_wh[item][last] - self._total_wh[item][first]) if valued else None,
            valued,
            available // self.interval,
            (period.end - period.start) // self.interval,
        )

    def _check_aligned(self, *values: datetime) -> None:
        minutes = self.interval // timedelta(minutes=1)
        if any(value.minute % minutes or value.second or value.microsecond for value in values):
            raise ValueError("時刻が、区間の長さの倍数になっていません")


def aggregate(data: EnergyData, item: EnergyItem, unit: Unit, period: Period) -> list[EnergyTotal]:
    """選択期間に重なる集計単位ごとの合計を、時刻の順に返す。

    データがない単位も含める。選択期間の外の値は合計に入れないため、合計の総和は選択期間の合計と一致する。
    """
    return [data.total(item, unit_period, period) for unit_period in split_by_unit(period, unit)]


def _columns(rows: Sequence[Reading]) -> dict[EnergyItem, list[Wh | None]]:
    columns: dict[EnergyItem, list[Wh | None]] = {item: [row.energy(item) for row in rows] for item in Item}
    net_charges = [_net_charge(row) for row in rows]
    columns[EstimatedItem.CHARGE] = [None if net is None else Wh(max(net, 0)) for net in net_charges]
    columns[EstimatedItem.DISCHARGE] = [None if net is None else Wh(max(-net, 0)) for net in net_charges]
    return columns


def _net_charge(row: Reading) -> int | None:
    """正味の充電量の推計値を返す。負なら放電を表す。4 項目のどれかが欠損していれば None を返す。

    丸めの誤差だけで出うる小さな値は、充電とも放電とも決められないため 0 とする。
    """
    if row.generation_wh is None or row.consumption_wh is None or row.sell_wh is None or row.buy_wh is None:
        return None

    net = row.generation_wh + row.buy_wh - row.consumption_wh - row.sell_wh
    return 0 if abs(net) <= NET_CHARGE_TOLERANCE_WH else net
