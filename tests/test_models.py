from datetime import UTC, datetime
from typing import Any

import pytest

from solar_energy_studio.models import InvalidDataError, MeanWh, Reading, Wh, to_kwh

START_AT = datetime(2030, 1, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("value", [None, 0, 1, 2**63 - 1])
def test_missing_value_and_non_negative_integer_are_accepted(value: Any) -> None:
    assert Reading(START_AT, value, None, None, None).generation_wh == value


@pytest.mark.parametrize("position", range(4))
# 3.0 と "3" は、SQLite では 3 として保存される。True は Python では整数の 1 と等しい
@pytest.mark.parametrize("value", [-1, 3.0, 3.21, "3", True, float("nan"), 2**63])
def test_invalid_energy_is_rejected_without_showing_value(position: int, value: Any) -> None:
    values: list[Any] = [Wh(0)] * 4
    values[position] = value

    with pytest.raises(InvalidDataError) as error:
        Reading(START_AT, *values)

    assert str(error.value) == "電力量は、Wh 単位の 0 以上の整数で指定してください"


@pytest.mark.parametrize("start_at", [datetime(2030, 1, 1, 10), "2030/01/01 10:00", 1893459600, None])
def test_start_without_timezone_is_rejected(start_at: Any) -> None:
    with pytest.raises(InvalidDataError, match="タイムゾーン"):
        Reading(start_at, None, None, None, None)


def test_energy_is_converted_to_kwh() -> None:
    assert to_kwh(Wh(12340)) == 12.34
    assert to_kwh(MeanWh(500.5)) == 0.5005
