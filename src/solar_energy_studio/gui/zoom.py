"""チャートの拡大。ブラウザから届く割合と、棒の番号・日時の範囲を変換する。"""

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from operator import attrgetter

from solar_energy_studio.analytics.periods import Period

# 1 本だけまで拡大すると、ECharts では縮小の操作で戻せなくなる
MIN_VISIBLE_BARS = 2

type Bars = tuple[int, int]
"""最初と最後の棒の番号。最後の棒も範囲に含む。"""


def parse_zoom(args: object, epoch: int) -> tuple[float, float] | None:
    """チャートの拡大の通知から、範囲の割合（0〜100）を取り出す。使えない通知なら None を返す。

    Args:
        args: ブラウザから届いた値。正しければ、始まり、終わり、描いたときの epoch の順に並ぶ。
        epoch: 今の表示の番号。期間などを切り替える前の通知が遅れて届いたら、番号が違うので捨てる。
    """
    match args:
        case [int() | float() as start, int() | float() as end, int() as drawn] if drawn == epoch:
            # 割合の計算の誤差で、わずかにはみ出すことがある
            if math.isfinite(start) and math.isfinite(end) and start <= end:
                return min(max(start, 0.0), 100.0), min(max(end, 0.0), 100.0)

    return None


def bars_from_percent(start: float, end: float, count: int) -> Bars:
    """割合を、ECharts と同じ丸め方で棒の番号に直す。0% が最初の棒、100% が最後の棒を表す。"""
    first, last = (math.floor(percent / 100 * (count - 1) + 0.5) for percent in (start, end))
    return first, last


def bars_from_period(units: Sequence[Period], zoom: Period | None) -> Bars:
    """拡大した範囲に重なる棒を返す。拡大していなければ、すべての棒を返す。

    集計単位を長くして 1 本だけになった場合は、隣の棒まで広げる。
    """
    whole = 0, len(units) - 1
    if zoom is None:
        return whole

    first = bisect_right(units, zoom.start, key=attrgetter("end"))
    last = bisect_left(units, zoom.end, key=attrgetter("start")) - 1
    if last - first < MIN_VISIBLE_BARS - 1:
        last = min(first + MIN_VISIBLE_BARS - 1, whole[1])
        first = max(last - MIN_VISIBLE_BARS + 1, 0)

    return first, last


def period_of_bars(units: Sequence[Period], bars: Bars, selected: Period) -> Period:
    """棒が表す期間を返す。両端の単位が選択期間からはみ出す部分は、棒の値に含まれないため除く。"""
    first, last = bars
    return Period(max(units[first].start, selected.start), min(units[last].end, selected.end))
