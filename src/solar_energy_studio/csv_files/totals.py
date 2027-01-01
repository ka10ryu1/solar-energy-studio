"""画面で選んだ期間と集計単位ごとの合計の CSV。見るためのもので、取り込み直せない。"""

from collections.abc import Mapping, Sequence
from datetime import timedelta

from solar_energy_studio.analytics.periods import Unit
from solar_energy_studio.analytics.totals import EnergyTotal
from solar_energy_studio.csv_files.values import encode_csv, format_datetime, format_wh
from solar_energy_studio.models import SOURCE_LABELS, EnergyItem, EstimatedItem, Item, SourceKind

_UNITS = {
    Unit.HOUR: "1時間ごと",
    Unit.DAY: "1日ごと",
    Unit.WEEK: "1週間ごと",
    Unit.MONTH: "1か月ごと",
    Unit.YEAR: "1年ごと",
}
_ITEMS: dict[EnergyItem, str] = {
    Item.GENERATION: "発電量",
    Item.CONSUMPTION: "消費量",
    Item.SELL: "売電量",
    Item.BUY: "買電量",
    EstimatedItem.CHARGE: "充電量【推計】",
    EstimatedItem.DISCHARGE: "放電量【推計】",
}
_PERIOD_COLUMNS = (
    "計測元",
    "集計単位",
    "期間の始まり(日本時間)",
    "期間の終わり(日本時間)",
    "期間の状態",
    "期間の全体(時間)",
)
HEADER = (
    *_PERIOD_COLUMNS,
    *(f"{name}{suffix}" for name in _ITEMS.values() for suffix in ("(kWh)", "の状態", "のデータがある時間")),
)


def write_totals(kind: SourceKind, unit: Unit, series: Mapping[EnergyItem, Sequence[EnergyTotal]]) -> bytes:
    """集計単位ごとの合計を書き出す。series には、どの項目も、同じ期間の合計を同じ順に渡す。"""
    return encode_csv(HEADER, (_row(kind, unit, totals) for totals in zip(*(series[i] for i in _ITEMS), strict=True)))


def is_totals_header(header: Sequence[str]) -> bool:
    """集計結果の CSV の見出しか。項目の列を減らして保存し直したファイルも、見分けられるようにする。"""
    return tuple(header[: len(_PERIOD_COLUMNS)]) == _PERIOD_COLUMNS


def _row(kind: SourceKind, unit: Unit, totals: Sequence[EnergyTotal]) -> list[str]:
    first = totals[0]
    row = [
        SOURCE_LABELS[kind],
        _UNITS[unit],
        format_datetime(first.period.start),
        format_datetime(first.period.end),
        # 選んだ期間かデータの範囲から、一部がはみ出している
        "途中" if first.is_partial else "全体",
        _hours(first, first.all_intervals),
    ]
    for total in totals:
        row += [format_wh(total.total_wh), _state(total), _hours(total, total.valued_intervals)]

    return row


def _state(total: EnergyTotal) -> str:
    missing = "算出不能" if isinstance(total.item, EstimatedItem) else "欠損"
    if total.available_intervals == 0:
        return "データなし"

    if total.valued_intervals == 0:
        return missing

    return f"一部{missing}" if total.missing_intervals else "揃っている"


def _hours(total: EnergyTotal, intervals: int) -> str:
    return f"{intervals * (total.period.end - total.period.start) / total.all_intervals / timedelta(hours=1):g}"
