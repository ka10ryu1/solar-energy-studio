"""架空の発電・消費データを作る。実データは参照しない。"""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

# 期間の終わり（この時刻は含まない）。実行日によって結果が変わらないように固定する
END = np.datetime64("2026-01-01T00:00", "m")
SEED = 5

# 計測値の 4 項目と、計測値から推計する充放電の 2 項目
COLUMNS = ("generation", "consumption", "sell", "buy", "charge", "discharge")


@dataclass(frozen=True)
class DatasetSpec:
    """架空データの条件。"""

    label: str
    step_minutes: int
    years: int


# 性能測定の条件。h は 1 時間値、m は 30 分値、数字は年数を表す
DATASETS = {
    "h3": DatasetSpec("1 時間値・3 年分", 60, 3),
    "h10": DatasetSpec("1 時間値・10 年分", 60, 10),
    "m10": DatasetSpec("30 分値・10 年分", 30, 10),
}


@dataclass(frozen=True)
class Dataset:
    """区間ごとの電力量（kWh）。欠損は NaN で表し、0 とは区別する。

    Attributes:
        times: 区間の始まりの時刻（日本時間の壁時計、分単位）。
        step_minutes: 区間の長さ（分）。
        values: 項目名ごとの値。
    """

    times: np.ndarray
    step_minutes: int
    values: dict[str, np.ndarray]

    @property
    def samples_per_day(self) -> int:
        """1 日あたりの区間の数。"""
        return 24 * 60 // self.step_minutes


def _simulate_battery(surplus: np.ndarray, capacity: float, limit: float) -> np.ndarray:
    """余剰を充電し、不足を放電で補う単純な蓄電池の、正味の充電量（放電は負）を返す。"""
    net = np.empty_like(surplus)
    stored = capacity / 2
    for i, value in enumerate(surplus.tolist()):
        amount = min(value, limit, capacity - stored) if value > 0 else max(value, -limit, -stored)
        stored += amount
        net[i] = amount

    return net


@lru_cache(maxsize=1)
def generate(name: str) -> Dataset:
    """架空データを作る。同じ名前なら毎回同じ値になる。

    Args:
        name: `DATASETS` のキー。
    """
    spec = DATASETS[name]
    rng = np.random.default_rng(SEED)
    start = np.datetime64(f"{2026 - spec.years}-01-01T00:00", "m")
    times = np.arange(start, END, np.timedelta64(spec.step_minutes, "m"))
    hours = spec.step_minutes / 60
    days = (times - start).astype(np.int64) // (24 * 60)
    hour = (times - times.astype("datetime64[D]")).astype(np.int64) / 60 + hours / 2
    season = np.cos(2 * np.pi * (days - 172) / 365.25)  # 夏至で 1、冬至で -1

    half_day = 6 + 1.2 * season
    sun = np.clip(np.cos((hour - 12) / half_day * np.pi / 2), 0, None) * (np.abs(hour - 12) < half_day)
    weather = rng.beta(3, 1.5, days[-1] + 1)[days]
    generation = (3.4 + 0.8 * season) * sun * weather * rng.uniform(0.85, 1.0, times.size) * hours

    peaks = 0.6 * np.exp(-((hour - 7.5) ** 2) / 2) + 1.1 * np.exp(-((hour - 20) ** 2) / 5)
    consumption = (0.3 + 0.25 * np.abs(season) + peaks) * rng.uniform(0.7, 1.3, times.size) * hours

    surplus = generation - consumption
    grid = surplus - _simulate_battery(surplus, capacity=8.0, limit=2.5 * hours)

    values = {
        "generation": generation,
        "consumption": consumption,
        "sell": np.clip(grid, 0, None),
        "buy": np.clip(-grid, 0, None),
    }
    per_day = 24 * 60 // spec.step_minutes
    # 欠損: 直近の数時間、1 か月ほど前の 2 日間、半年前の 1 区間
    gaps = [(-3 * per_day + per_day // 2, per_day // 5), (-40 * per_day, 2 * per_day), (-180 * per_day, 1)]
    for column in values.values():
        np.round(column, 2, out=column)
        for offset, length in gaps:
            column[times.size + offset : times.size + offset + length] = np.nan

    # docs/data-sources.md の式による推計。同じ区間の充電と放電は差し引いた値しか分からない
    net = np.round(values["generation"] + values["buy"] - values["consumption"] - values["sell"], 2)
    values["charge"] = np.where(np.isnan(net), np.nan, np.clip(net, 0, None))
    values["discharge"] = np.where(np.isnan(net), np.nan, np.clip(-net, 0, None))
    return Dataset(times, spec.step_minutes, values)
