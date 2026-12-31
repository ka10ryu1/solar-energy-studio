"""画面上部のサマリーに出す文字を組み立てる。"""

from collections.abc import Mapping
from dataclasses import dataclass

from solar_energy_studio.analytics.metrics import PeriodComparison
from solar_energy_studio.analytics.periods import Period
from solar_energy_studio.analytics.totals import EnergyTotal
from solar_energy_studio.config import MIN_COVERAGE
from solar_energy_studio.gui.text import (
    BASE_LABELS,
    ITEM_LABELS,
    NOT_COMPUTABLE,
    coverage_note,
    format_coverage,
    format_hours_period,
    format_kwh,
    format_length,
    format_period,
    hours_note,
    missing_label,
)
from solar_energy_studio.gui.view import DashboardView
from solar_energy_studio.models import Item, MeanWh


@dataclass(frozen=True, slots=True)
class Figure:
    """項目 1 つの合計。note は、データが揃っていない場合の説明。"""

    label: str
    value: str
    note: str | None


@dataclass(frozen=True, slots=True)
class Comparison:
    """発電量の比較。

    Attributes:
        change: 増減率と増減量。
        reason: 増減率や増減量を出せない理由。出せる場合は None。
        base: 比較元の期間と合計。比較できる期間がなければ None。
        notes: 比べるときの注意。日数の違いなど。
    """

    change: str
    reason: str | None
    base: str | None
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Summary:
    """サマリーに出す内容。"""

    period: str
    generation: Figure
    comparison: Comparison
    others: tuple[Figure, ...]


@dataclass(frozen=True, slots=True)
class VisibleRange:
    """グラフに表示中の範囲と、項目ごとの合計。"""

    state: str
    period: str
    figures: Mapping[Item, Figure]


def build_visible_range(period: Period, selected: Period, totals: Mapping[Item, EnergyTotal]) -> VisibleRange:
    """表示中の範囲の内容を返す。選択期間の全体を表示していれば、そのことが分かるようにする。"""
    return VisibleRange(
        "表示中の範囲（選んだ期間の全体）" if period == selected else "表示中の範囲（拡大中）",
        f"{format_hours_period(period)}（{format_length(period)}）",
        {item: Figure(f"{ITEM_LABELS[item]}量", _energy(total), hours_note(total)) for item, total in totals.items()},
    )


def build_summary(view: DashboardView) -> Summary:
    """サマリーの内容を返す。"""
    return Summary(
        f"{format_period(view.period)}（{format_length(view.period)}）",
        _figure(view.totals[Item.GENERATION]),
        _comparison(view),
        tuple(_figure(view.totals[item]) for item in (Item.CONSUMPTION, Item.SELL, Item.BUY)),
    )


def _figure(total: EnergyTotal) -> Figure:
    return Figure(f"{ITEM_LABELS[total.item]}量", _energy(total), coverage_note(total))


def _energy(total: EnergyTotal) -> str:
    return missing_label(total) if total.total_wh is None else f"{format_kwh(total.total_wh)} kWh"


def _comparison(view: DashboardView) -> Comparison:
    if view.comparison is None:
        return Comparison(f"比較 {NOT_COMPUTABLE}", "1年より長い期間は、前年同期と重なるため比べられません", None, ())

    comparison, name = view.comparison[1], BASE_LABELS[view.comparison[0]]
    base = comparison.base
    base_note = coverage_note(base)
    notes = [f"{name}の{base_note}"] if base_note is not None else []
    if comparison.current.period != view.period:
        notes.append(f"データがある {format_period(comparison.current.period)} の分で比べています")

    if comparison.has_different_length:
        lengths = f"選択期間 {format_length(comparison.current.period)}、比較元 {format_length(base.period)}"
        daily = (
            f"選択期間 {_daily_mean(comparison.current_daily_mean_wh)}、"
            f"比較元 {_daily_mean(comparison.base_daily_mean_wh)}"
        )
        notes += [f"日数が違います：{lengths}", f"1日あたりの平均：{daily}"]

    return Comparison(
        f"{name}比 {_change(comparison)}",
        _reason(comparison, name),
        f"{name} {format_period(base.period)}：{_energy(base)}",
        tuple(notes),
    )


def _change(comparison: PeriodComparison) -> str:
    delta_wh, rate = comparison.delta_wh, comparison.rate
    if delta_wh is None:
        return NOT_COMPUTABLE

    symbol = "±" if delta_wh == 0 else "▲ +" if delta_wh > 0 else "▼ -"
    # 向きは記号で示すため、数値は絶対値にする。符号を残すと、丸めて 0 になる減少が「-0.0%」と「+0.0%」で揺れる
    percent = NOT_COMPUTABLE if rate is None else f"{symbol}{abs(rate):,.1%}"
    sign = symbol[-1]
    return f"{percent}（{sign}{format_kwh(MeanWh(abs(delta_wh)))} kWh）"


def _reason(comparison: PeriodComparison, name: str) -> str | None:
    if comparison.delta_wh is not None:
        return None if comparison.rate is not None else f"{name}の発電量が 0 のため、増減率を計算できません"

    short = [
        f"{label}は {format_coverage(total)}"
        for label, total in (("選択期間", comparison.current), (name, comparison.base))
        if not total.is_sufficient
    ]
    return f"比較には {MIN_COVERAGE:.0%} 以上のデータが必要です（{'、'.join(short)}）"


def _daily_mean(mean_wh: MeanWh | None) -> str:
    return NOT_COMPUTABLE if mean_wh is None else f"{format_kwh(mean_wh)} kWh"
