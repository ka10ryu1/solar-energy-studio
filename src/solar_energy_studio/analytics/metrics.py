"""期間の統計、移動平均、期間どうしの比較。"""

from dataclasses import dataclass
from datetime import timedelta
from operator import itemgetter

from solar_energy_studio.analytics.periods import (
    ComparisonBase,
    Period,
    Unit,
    available_comparisons,
    comparison_periods,
    split_by_unit,
)
from solar_energy_studio.analytics.totals import EnergyData, EnergyTotal, aggregate
from solar_energy_studio.models import EnergyItem, MeanWh, Wh

_DAY = timedelta(days=1)
_WINDOW_DAYS = (7, 30, 90)
_LONGEST_UNIT_DAYS = {Unit.HOUR: 1, Unit.DAY: 1, Unit.WEEK: 7, Unit.MONTH: 31, Unit.YEAR: 366}


@dataclass(frozen=True, slots=True)
class PeriodSummary:
    """選択期間の統計。最大・最小・平均は、集計単位ごとの合計から求める。

    Attributes:
        total: 選択期間の合計。
        maximum: 合計が最大の単位。途中までの単位や、欠損の多い単位も対象にする。値がある単位がなければ None。
        minimum: 合計が最小の単位。途中までの単位と、充足率が足りない単位を除く。対象の単位がなければ None。
        mean_wh: 1 単位あたりの平均。対象の単位は最小と同じ。
        mean_units: 平均と最小の対象にした単位の数。
    """

    total: EnergyTotal
    maximum: EnergyTotal | None
    minimum: EnergyTotal | None
    mean_wh: MeanWh | None
    mean_units: int


@dataclass(frozen=True, slots=True)
class MovingAverage:
    """集計単位 1 つに対応する移動平均。

    Attributes:
        item: 項目。`EstimatedItem` なら推計値を表す。
        period: 集計単位の全体の期間。
        mean_wh: 窓の平均を、集計単位の長さに換算した電力量。算出不能なら None。
        coverage: 窓の充足率（0〜1）。データの範囲より後の単位では、窓を置かないため 0 とする。
    """

    item: EnergyItem
    period: Period
    mean_wh: MeanWh | None
    coverage: float


@dataclass(frozen=True, slots=True)
class PeriodComparison:
    """選択期間と比較元の比較。どちらかの充足率が足りなければ、増減量と増減率は None になる。

    Attributes:
        current: 選択期間の合計。途中でデータが終わっている場合は、データの終わりまでを期間とする。
        base: 比較元の合計。
        delta_wh: 増減量。減っていれば負になる。
        rate: 増減率。0.1 なら 10% の増加を表す。比較元が 0 なら None。
        current_daily_mean_wh: 選択期間の 1 日あたりの平均。
        base_daily_mean_wh: 比較元の 1 日あたりの平均。
    """

    current: EnergyTotal
    base: EnergyTotal
    delta_wh: Wh | None
    rate: float | None
    current_daily_mean_wh: MeanWh | None
    base_daily_mean_wh: MeanWh | None

    @property
    def has_different_length(self) -> bool:
        """2 つの期間の長さが違うか。違う場合は、電力量が同じ調子でも増減量と増減率が 0 にならない。"""
        current, base = self.current.period, self.base.period
        return current.end - current.start != base.end - base.start


def summarize(data: EnergyData, item: EnergyItem, unit: Unit, period: Period) -> PeriodSummary:
    """選択期間の合計・最大・最小・平均を返す。最大・最小が同じ値なら、早いほうを返す。"""
    valued = [(total.total_wh, total) for total in aggregate(data, item, unit, period) if total.total_wh is not None]
    comparable = [(wh, total) for wh, total in valued if total.is_sufficient and not total.is_partial]
    return PeriodSummary(
        data.total(item, period),
        max(valued, key=itemgetter(0))[1] if valued else None,
        min(comparable, key=itemgetter(0))[1] if comparable else None,
        MeanWh(sum(wh for wh, _ in comparable) / len(comparable)) if comparable else None,
        len(comparable),
    )


def available_windows(unit: Unit) -> tuple[int, ...]:
    """集計単位で使える移動平均の日数を返す。集計単位より短くなりうる日数は除く。"""
    return tuple(days for days in _WINDOW_DAYS if days >= _LONGEST_UNIT_DAYS[unit])


def moving_average(
    data: EnergyData, item: EnergyItem, unit: Unit, period: Period, window_days: int
) -> list[MovingAverage]:
    """選択期間に重なる集計単位ごとの移動平均を、`aggregate` と同じ順に返す。

    集計単位の終わりまでの `window_days` 日間を平均する。窓には、選択期間の外のデータも使う。

    Raises:
        ValueError: 集計単位で使えない日数を指定した場合。
    """
    if window_days not in available_windows(unit):
        raise ValueError("この集計単位では使えない移動平均の日数です")

    return [_window_mean(data, item, unit_period, window_days) for unit_period in split_by_unit(period, unit)]


def compare(data: EnergyData, item: EnergyItem, period: Period, base: ComparisonBase) -> PeriodComparison:
    """選択期間を、比較対象の期間と比べる。

    Raises:
        ValueError: 比較元が選択期間と重なる場合。
    """
    if base not in available_comparisons(period):
        raise ValueError("選択期間が長すぎて、この比較対象とは比べられません")

    data_end = None if data.period is None else data.period.end
    current_period, base_period = comparison_periods(period, base, data_end)
    current, previous = data.total(item, current_period), data.total(item, base_period)
    delta_wh, rate = None, None
    if (
        current.is_sufficient
        and previous.is_sufficient
        and current.total_wh is not None
        and previous.total_wh is not None
    ):
        delta_wh = Wh(current.total_wh - previous.total_wh)
        rate = delta_wh / previous.total_wh if previous.total_wh else None

    return PeriodComparison(
        current, previous, delta_wh, rate, _daily_mean(data, item, current_period), _daily_mean(data, item, base_period)
    )


def _window_mean(data: EnergyData, item: EnergyItem, unit_period: Period, window_days: int) -> MovingAverage:
    if data.period is None or data.period.end <= unit_period.start:
        return MovingAverage(item, unit_period, None, 0.0)

    # 集計途中の単位では、データがない先の時間を窓に含めない
    end = min(unit_period.end, data.period.end)
    window = data.total(item, Period(end - window_days * _DAY, end))
    mean_wh = _mean_wh(window, (unit_period.end - unit_period.start) // data.interval)
    return MovingAverage(item, unit_period, mean_wh, window.coverage)


def _daily_mean(data: EnergyData, item: EnergyItem, period: Period) -> MeanWh | None:
    """1 日あたりの平均を返す。欠損は除いて平均する。

    1 日に満たない端数を含めると時間帯が偏るため、始まりから数えた丸 1 日の分だけを使う。
    """
    days = (period.end - period.start) // _DAY
    if days == 0:
        return None

    return _mean_wh(data.total(item, Period(period.start, period.start + days * _DAY)), _DAY // data.interval)


def _mean_wh(total: EnergyTotal, intervals: int) -> MeanWh | None:
    """値がある区間の平均を、指定した区間の数の電力量に換算する。充足率が足りなければ None を返す。"""
    if total.total_wh is None or not total.is_sufficient:
        return None

    return MeanWh(total.total_wh * intervals / total.valued_intervals)
