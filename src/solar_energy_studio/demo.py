"""開発と動作の確認に使う、架空の計測値を作る。

発電・消費の大きさと変動は、一般的な家庭を想定して仮に決めた。実データも、それを加工した値も使っていない。
"""

import math
import random
from datetime import date, datetime, time, timedelta

from solar_energy_studio.models import JST, Reading, Wh

INTERVAL_MINUTES = 60

_SEED = 9
_DAY = timedelta(days=1)
_DAYS = 3 * 365 + 1

_BATTERY_WH = 6000
_BATTERY_LIMIT_WH = 2000
# 充電した電力量のうち、蓄電池にたまる割合。残りは変換の損失とする
_CHARGE_EFFICIENCY = 0.9
# 日射がこれより弱い日は、系統からも充電する
_CLEAR_SUNSHINE = 0.7

# 欠損を入れる日。最後の日から数えた日数で決め、直近の 1 週間・1 か月・1 年のどれを表示しても含まれるようにする
_DAYS_WITHOUT_ROWS = frozenset({12, 200, 201, 400})
_ALL_MISSING_HOURS = {4: range(9, 15)}
_CONSUMPTION_MISSING_HOURS = {20: range(18, 22)}


def generate_readings(last_day: date) -> tuple[Reading, ...]:
    """last_day までの 3 年分の計測値を、時刻の順に返す。同じ last_day なら、毎回同じ値になる。

    季節・天候・時間帯による変動、蓄電池の充放電（系統からの充電を含む）と、欠損を含む。
    欠損には、行がない日と、値が None の区間がある。
    """
    rng = random.Random(_SEED)  # noqa: S311 架空データの再現のためで、暗号には使わない
    stored_wh = _BATTERY_WH / 2
    readings: list[Reading] = []
    for days_ago in reversed(range(_DAYS)):
        day = last_day - days_ago * _DAY
        season = _season(day)
        sunshine = _sunshine(rng, day)
        for hour in range(24):
            generation_wh = _to_tens(_generation(rng, season, sunshine, hour))
            consumption_wh = _to_tens(_consumption(rng, season, day, hour))
            charge_wh = _to_tens(_net_charge(generation_wh - consumption_wh, stored_wh, sunshine, hour))
            stored_wh += charge_wh * _CHARGE_EFFICIENCY if charge_wh > 0 else charge_wh
            grid_wh = consumption_wh + charge_wh - generation_wh
            if days_ago in _DAYS_WITHOUT_ROWS:
                continue

            is_missing = hour in _ALL_MISSING_HOURS.get(days_ago, ())
            is_consumption_missing = is_missing or hour in _CONSUMPTION_MISSING_HOURS.get(days_ago, ())
            readings.append(
                Reading(
                    datetime.combine(day, time(hour), JST),
                    None if is_missing else Wh(generation_wh),
                    None if is_consumption_missing else Wh(consumption_wh),
                    None if is_missing else Wh(max(-grid_wh, 0)),
                    None if is_missing else Wh(max(grid_wh, 0)),
                )
            )

    return tuple(readings)


def _season(day: date) -> float:
    """夏至の頃に 1、冬至の頃に -1 になる値を返す。"""
    return math.cos(2 * math.pi * (day.timetuple().tm_yday - 172) / 365.25)


def _sunshine(rng: random.Random, day: date) -> float:
    """快晴を 1 とした、その日の日射の強さを返す。梅雨の時期は雨と曇りを増やす。"""
    rainy, cloudy = (0.4, 0.35) if day.month in {6, 7} else (0.2, 0.3)
    draw = rng.random()
    if draw < rainy:
        return rng.uniform(0.05, 0.2)

    if draw < rainy + cloudy:
        return rng.uniform(0.35, 0.65)

    return rng.uniform(0.8, 1.0)


def _generation(rng: random.Random, season: float, sunshine: float, hour: int) -> float:
    from_noon = hour + 0.5 - 12
    half_day = 6 + 1.2 * season
    noise = rng.uniform(0.85, 1.0)
    if abs(from_noon) >= half_day:
        return 0.0

    return (3300 + 700 * season) * math.cos(from_noon / half_day * math.pi / 2) * sunshine * noise


def _consumption(rng: random.Random, season: float, day: date, hour: int) -> float:
    morning = 500 * math.exp(-((hour + 0.5 - 7.5) ** 2) / 2)
    evening = 900 * math.exp(-((hour + 0.5 - 20) ** 2) / 5)
    is_holiday_daytime = day.isoweekday() in {6, 7} and hour in range(9, 18)
    return (300 + 250 * abs(season) + morning + evening + 200 * is_holiday_daytime) * rng.uniform(0.7, 1.3)


def _net_charge(surplus_wh: int, stored_wh: float, sunshine: float, hour: int) -> float:
    """1 時間の充電量を返す。放電は負にする。"""
    room_wh = (_BATTERY_WH - stored_wh) / _CHARGE_EFFICIENCY
    if hour in range(2, 5) and sunshine < _CLEAR_SUNSHINE:
        # 晴れない日は、深夜のうちに系統から充電しておく
        return min(1500, room_wh)

    if surplus_wh > 0:
        return min(surplus_wh, _BATTERY_LIMIT_WH, room_wh)

    return -min(-surplus_wh, _BATTERY_LIMIT_WH, stored_wh)


def _to_tens(value: float) -> int:
    """CSV の 0.01 kWh に合わせて、10 Wh 単位に切り捨てる。負の値は 0 に近いほうへそろえる。"""
    return int(value / 10) * 10
