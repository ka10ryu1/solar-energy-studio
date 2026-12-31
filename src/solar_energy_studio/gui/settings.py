"""ブラウザに保存する表示設定。保存された文字列は信用せず、使えない項目だけを既定値に戻す。"""

import json
import logging
from collections.abc import Callable, ItemsView, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from solar_energy_studio.analytics.metrics import available_windows
from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span, Unit, period_of_days
from solar_energy_studio.gui.selection import ITEMS
from solar_energy_studio.models import EnergyItem

# 任意期間に指定できる日付の範囲。日付の計算で扱える範囲を超えず、どの長さでも月ごとの表示を選べるようにする
FIRST_DATE, LAST_DATE = date(2000, 1, 1), date(2099, 12, 31)

# 形を変えて、前の設定を読めなくなったら増やす
_VERSION = 1
# 正しい設定は 1000 文字に満たない。長すぎる文字列は、読み解く前に捨てる
_MAX_LENGTH = 4096
# 最初に表示する移動平均。週ごとの 7 日平均は、すべて揃った週では棒と同じ値になるため、最初は表示しない。
# 時間ごとでは、1 日の中の上下に対してほぼ水平な線になるため、最初は表示しない
_DEFAULT_WINDOWS = {
    Unit.HOUR: frozenset[int](),
    Unit.DAY: frozenset({7, 30}),
    Unit.WEEK: frozenset({30, 90}),
    Unit.MONTH: frozenset({90}),
    Unit.YEAR: frozenset[int](),
}

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Settings:
    """利用者が選んだ表示設定。今の期間では使えない単位や比較対象も、選んだまま覚えておく。

    Attributes:
        span: 期間の選び方。
        custom: 任意期間。一度も選んでいなければ None。
        units: 期間の選び方ごとに、最後に選んだ集計単位。
        base: 比較対象。
        items: 表示する項目。
        windows: 集計単位ごとの、表示する移動平均の日数。
        is_dark: 暗い表示にするか。
        is_table: グラフの代わりに数値一覧を表示するか。
    """

    span: Span = Span.MONTH
    custom: Period | None = None
    units: Mapping[Span, Unit] = field(default_factory=dict)
    base: ComparisonBase = ComparisonBase.PREVIOUS_YEAR
    items: frozenset[EnergyItem] = frozenset(ITEMS)
    windows: Mapping[Unit, frozenset[int]] = field(default_factory=lambda: dict(_DEFAULT_WINDOWS))
    is_dark: bool = False
    is_table: bool = False


def dump_settings(settings: Settings) -> str:
    """保存する文字列を返す。計測値は含まない。"""
    return json.dumps(
        {
            "version": _VERSION,
            "span": settings.span,
            "custom": None if settings.custom is None else [day.isoformat() for day in days_of(settings.custom)],
            "units": settings.units,
            "base": settings.base,
            "items": sorted(settings.items),
            "windows": {unit: sorted(days) for unit, days in settings.windows.items()},
            "is_dark": settings.is_dark,
            "is_table": settings.is_table,
        }
    )


def parse_settings(raw: object) -> Settings:
    """保存された文字列から設定を作る。使えない項目は既定値に戻し、値を含めずにログへ残す。

    Args:
        raw: ブラウザから受け取った値。何も保存されていなければ None。
    """
    if raw is None:
        return Settings()

    saved = _decode(raw)
    if saved is None:
        return Settings()

    values: dict[str, Any] = {}
    for name, parse in _PARSERS.items():
        try:
            values[name] = parse(saved[name])
        except KeyError, TypeError, ValueError, RecursionError:
            # 入れ子の深い値では、エラーの文を作るときにも再帰の上限を超える
            logger.warning("settings field reset: field=%s", name)

    settings = Settings(**values)
    if settings.span is Span.CUSTOM and settings.custom is None:
        logger.warning("settings field reset: field=span")
        values.pop("span")
        return Settings(**values)

    return settings


def parse_custom_period(first: str, last: str) -> Period:
    """「2030-03-01」の形の日付 2 つから、任意期間を作る。

    Raises:
        ValueError: 期間にできない場合。メッセージは、そのまま画面に出せる。
    """
    try:
        first_date, last_date = date.fromisoformat(first), date.fromisoformat(last)
    except ValueError as error:
        raise ValueError("開始日と終了日の両方に、正しい日付を入力してください") from error

    if not (FIRST_DATE <= first_date <= LAST_DATE and FIRST_DATE <= last_date <= LAST_DATE):
        raise ValueError(f"日付は、{FIRST_DATE.year}年から{LAST_DATE.year}年までで入力してください")

    if last_date < first_date:
        raise ValueError("終了日は、開始日と同じ日か、それより後にしてください")

    return period_of_days(first_date, last_date)


def days_of(period: Period) -> tuple[date, date]:
    """日単位の期間の、最初の日と最後の日を返す。"""
    return period.start.date(), (period.end - timedelta(days=1)).date()


def _decode(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, str) or len(raw) > _MAX_LENGTH:
        logger.warning("settings ignored: reason=type_or_length")
        return None

    try:
        saved = json.loads(raw)
    except ValueError, RecursionError:
        # 再帰の上限はスタックの大きさで変わり、短い文字列でも超えることがある
        logger.warning("settings ignored: reason=invalid_json")
        return None

    if not isinstance(saved, dict) or saved.get("version") != _VERSION:
        logger.warning("settings ignored: reason=format_version")
        return None

    return saved


def _parse_custom(value: Any) -> Period | None:
    if value is None:
        return None

    first, last = value
    return parse_custom_period(first, last)


def _parse_units(value: Any) -> dict[Span, Unit]:
    return {Span(span): Unit(unit) for span, unit in _entries(value)}


def _parse_items(value: Any) -> frozenset[EnergyItem]:
    if not isinstance(value, list) or not set(value) <= set(ITEMS):
        raise ValueError("項目が正しくありません")

    return frozenset(item for item in ITEMS if item in value)


def _parse_windows(value: Any) -> dict[Unit, frozenset[int]]:
    return _DEFAULT_WINDOWS | {Unit(unit): _parse_days(Unit(unit), days) for unit, days in _entries(value)}


def _parse_days(unit: Unit, days: Any) -> frozenset[int]:
    if not isinstance(days, list) or not set(days) <= set(available_windows(unit)):
        raise ValueError("移動平均の日数が正しくありません")

    return frozenset(window for window in available_windows(unit) if window in days)


def _entries(value: Any) -> ItemsView[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("名前と値の組ではありません")

    return value.items()


def _parse_bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError("真偽値ではありません")

    return value


# 項目の名前は、Settings の属性と、保存する JSON で共通にする
_PARSERS: Mapping[str, Callable[[Any], Any]] = {
    "span": Span,
    "custom": _parse_custom,
    "units": _parse_units,
    "base": ComparisonBase,
    "items": _parse_items,
    "windows": _parse_windows,
    "is_dark": _parse_bool,
    "is_table": _parse_bool,
}
