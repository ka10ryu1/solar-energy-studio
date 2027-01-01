"""計測値の型と、入力値の検証。"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import NewType

# zoneinfo は Windows で追加のパッケージが必要になる。日本には夏時間がないため、固定の差で足りる
JST = timezone(timedelta(hours=9))

Wh = NewType("Wh", int)
# 平均など、Wh の整数にならない計算結果
MeanWh = NewType("MeanWh", float)
# 画面に表示する単位。保存と集計には使わない
Kwh = NewType("Kwh", float)

# SQLite の整数の上限
MAX_WH = 2**63 - 1


class InvalidDataError(ValueError):
    """取り込めない値や時刻。メッセージには、計測値・時刻・ファイル名を含めない。"""


class Item(StrEnum):
    """計測値の項目。"""

    GENERATION = "generation"
    CONSUMPTION = "consumption"
    SELL = "sell"
    BUY = "buy"


class EstimatedItem(StrEnum):
    """計測値から推計する項目。計測値の `Item` と区別する。"""

    CHARGE = "charge"
    DISCHARGE = "discharge"


type EnergyItem = Item | EstimatedItem


class SourceKind(StrEnum):
    """計測元の種類。計測元は種類ごとに 1 つだけ作る。"""

    ACTUAL = "actual"
    DEMO = "demo"


# 画面、DB の計測元の名前、CSV の「計測元」の列で共通に使う。変えると、書き出し済みの CSV を取り込めなくなる
SOURCE_LABELS = {SourceKind.ACTUAL: "実データ", SourceKind.DEMO: "架空データ"}


@dataclass(frozen=True, slots=True)
class Reading:
    """1 つの区間の計測値。欠損は None で表し、0 と区別する。

    Attributes:
        start_at: 区間の始まり。タイムゾーンが必要。
        generation_wh: 発電量。
        consumption_wh: 消費量。
        sell_wh: 売電量。
        buy_wh: 買電量。

    Raises:
        InvalidDataError: 時刻にタイムゾーンがない場合、または電力量が 0 以上の整数でない場合。
    """

    start_at: datetime
    generation_wh: Wh | None
    consumption_wh: Wh | None
    sell_wh: Wh | None
    buy_wh: Wh | None

    def __post_init__(self) -> None:
        if not is_aware(self.start_at):
            raise InvalidDataError("区間の始まりは、タイムゾーンのある日時で指定してください")

        for value in (self.generation_wh, self.consumption_wh, self.sell_wh, self.buy_wh):
            # kWh の小数や文字列の一部は SQLite が整数に変換して受け入れるため、ここで型を確かめる。
            # bool は int の派生型なので、isinstance では区別できない
            if value is not None and (type(value) is not int or not 0 <= value <= MAX_WH):
                raise InvalidDataError("電力量は、Wh 単位の 0 以上の整数で指定してください")

    def energy(self, item: Item) -> Wh | None:
        """指定した項目の電力量を返す。"""
        match item:
            case Item.GENERATION:
                return self.generation_wh
            case Item.CONSUMPTION:
                return self.consumption_wh
            case Item.SELL:
                return self.sell_wh
            case Item.BUY:
                return self.buy_wh


@dataclass(frozen=True, slots=True)
class ValueChange:
    """保存済みの値の変更。old_wh が None の場合は、欠損の補完を表す。"""

    start_at: datetime
    item: Item
    old_wh: Wh | None
    new_wh: Wh


def to_kwh(energy_wh: Wh | MeanWh) -> Kwh:
    """Wh の電力量を、表示に使う kWh に変換する。"""
    return Kwh(energy_wh / 1000)


def is_aware(value: object) -> bool:
    """タイムゾーンのある日時かどうかを返す。"""
    return isinstance(value, datetime) and value.utcoffset() is not None
