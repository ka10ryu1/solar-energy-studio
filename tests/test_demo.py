from datetime import date, timedelta

import pytest
from storage_helpers import jst

from solar_energy_studio.analytics.periods import Span, Unit, recent_period
from solar_energy_studio.analytics.totals import EnergyData, aggregate
from solar_energy_studio.demo import INTERVAL_MINUTES, generate_readings
from solar_energy_studio.models import Item, Reading

LAST_DAY = date(2030, 6, 30)


@pytest.fixture(scope="module")
def readings() -> tuple[Reading, ...]:
    return generate_readings(LAST_DAY)


@pytest.fixture(scope="module")
def data(readings: tuple[Reading, ...]) -> EnergyData:
    return EnergyData(readings, INTERVAL_MINUTES)


def total_in(readings: tuple[Reading, ...], item: Item, months: set[int], hours: set[int]) -> int:
    return sum(r.energy(item) or 0 for r in readings if r.start_at.month in months and r.start_at.hour in hours)


def test_same_last_day_gives_same_readings(readings: tuple[Reading, ...]) -> None:
    assert generate_readings(LAST_DAY) == readings


def test_readings_cover_three_years_up_to_last_day(readings: tuple[Reading, ...]) -> None:
    assert readings[0].start_at == jst("2027/07/01 00:00")
    assert readings[-1].start_at == jst("2030/06/30 23:00")


def test_generation_varies_with_season_and_time(readings: tuple[Reading, ...]) -> None:
    daytime, night = set(range(8, 16)), {0, 1, 2, 3, 21, 22, 23}

    assert total_in(readings, Item.GENERATION, set(range(1, 13)), night) == 0
    assert total_in(readings, Item.GENERATION, {4, 5}, daytime) > 1.5 * total_in(
        readings, Item.GENERATION, {12, 1}, daytime
    )


def test_generation_varies_with_weather(data: EnergyData) -> None:
    period = recent_period(jst("2030/06/01 00:00"), Span.MONTH)
    totals = [total.total_wh for total in aggregate(data, Item.GENERATION, Unit.DAY, period)]
    values = [value for value in totals if value is not None]

    assert max(values) > 3 * min(values)


def test_battery_is_charged_from_grid(readings: tuple[Reading, ...]) -> None:
    # 発電のない深夜に、消費より多く買っていれば、系統から充電している
    assert any(
        reading.start_at.hour < 4
        and reading.generation_wh == 0
        and reading.buy_wh is not None
        and reading.consumption_wh is not None
        and reading.buy_wh > reading.consumption_wh
        for reading in readings
    )


@pytest.mark.parametrize("span", [Span.WEEK, Span.MONTH, Span.THREE_MONTHS, Span.SIX_MONTHS, Span.YEAR])
def test_spans_of_week_or_longer_include_missing_values(data: EnergyData, span: Span) -> None:
    assert data.period is not None

    assert data.total(Item.GENERATION, recent_period(data.period.end, span)).missing_intervals > 0


def test_recent_month_has_missing_partial_and_zero_days(data: EnergyData) -> None:
    period = recent_period(jst("2030/07/01 00:00"), Span.MONTH)
    consumption = aggregate(data, Item.CONSUMPTION, Unit.DAY, period)

    assert [total.valued_intervals for total in consumption if total.valued_intervals < 24] == [20, 0, 18]
    assert any(total.total_wh == 0 for total in aggregate(data, Item.SELL, Unit.DAY, period))


@pytest.mark.parametrize("last_day", [date(2028, 2, 29), date(2030, 12, 31)])
def test_any_last_day_is_accepted(last_day: date) -> None:
    readings = generate_readings(last_day)
    first, last = readings[0].start_at, readings[-1].start_at

    assert last.date() == last_day
    assert last - first == timedelta(days=3 * 365 + 1, hours=-1)
