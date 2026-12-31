"""ブラウザに保存する設定のテスト。保存された値は、利用者や古い版のアプリが書き換えていることがある。"""

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from analytics_helpers import day, days

from solar_energy_studio.analytics.periods import ComparisonBase, Period, Span, Unit
from solar_energy_studio.gui.settings import Settings, days_of, dump_settings, parse_custom_period, parse_settings
from solar_energy_studio.models import EstimatedItem, Item

CHANGED = Settings(
    span=Span.CUSTOM,
    custom=days("2027/12/30", "2028/02/29"),
    units={Span.MONTH: Unit.HOUR, Span.ALL: Unit.YEAR},
    base=ComparisonBase.PREVIOUS_WEEK,
    items=frozenset({Item.GENERATION, EstimatedItem.CHARGE}),
    windows={
        Unit.HOUR: frozenset({7}),
        Unit.DAY: frozenset(),
        Unit.WEEK: frozenset({30}),
        Unit.MONTH: frozenset({90}),
        Unit.YEAR: frozenset(),
    },
    is_dark=True,
    is_table=True,
)


def saved(**changes: object) -> str:
    """正しい設定の一部を書き換えた、保存済みの文字列を返す。"""
    return json.dumps(json.loads(dump_settings(CHANGED)) | changes)


@pytest.mark.parametrize("settings", [Settings(), CHANGED, Settings(items=frozenset())])
def test_settings_are_restored(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    assert parse_settings(dump_settings(settings)) == settings
    assert caplog.records == []


def test_custom_period_is_saved_as_first_and_last_day() -> None:
    assert json.loads(dump_settings(CHANGED))["custom"] == ["2027-12-30", "2028-02-29"]


def test_nothing_saved_gives_defaults_without_warning(caplog: pytest.LogCaptureFixture) -> None:
    assert parse_settings(None) == Settings()
    assert caplog.records == []


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        "null",
        "[]",
        "3",
        "[" * 4000,
        # 読めても、長すぎるものは使わない
        dump_settings(CHANGED) + " " * 4096,
        "[" * 200_000,
        '{"version": 0}',
        '{"span": "week"}',
        saved(version=2),
        5,
        {"version": 1},
    ],
)
def test_unreadable_settings_are_replaced_by_defaults(raw: object, caplog: pytest.LogCaptureFixture) -> None:
    assert parse_settings(raw) == Settings()
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert record.getMessage().startswith("settings ignored: reason=")


@pytest.mark.parametrize("name", ["span", "base"])
def test_deeply_nested_settings_are_reset_on_small_stack(name: str, caplog: pytest.LogCaptureFixture) -> None:
    # 再帰の上限はスタックの大きさで決まるため、小さいスタックに固定して確かめる。
    # 浅い方から順に、項目の検証だけで上限を超える深さと、JSON を読む段階で超える深さを通る
    texts = [saved(**{name: "@"}).replace('"@"', "[" * depth + "]" * depth) for depth in range(100, 1701, 100)]
    default_size = threading.stack_size(256 * 1024)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            restored = list(executor.map(parse_settings, texts))
    finally:
        threading.stack_size(default_size)

    assert [getattr(settings, name) for settings in restored] == [getattr(Settings(), name)] * len(texts)
    assert len(caplog.records) == len(texts)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("span", "decade"),
        ("span", None),
        ("span", ["month"]),
        ("units", {"month": "minute"}),
        ("units", {"decade": "day"}),
        ("units", []),
        ("base", "tomorrow"),
        ("items", ["generation", "price"]),
        ("items", "generation"),
        ("items", [["generation"]]),
        ("windows", {"day": [8]}),
        # 1 か月ごとでは、7 日平均を使えない
        ("windows", {"month": [7]}),
        ("windows", {"day": 7}),
        ("windows", None),
        ("is_dark", "yes"),
        ("is_dark", 1),
        ("is_table", None),
    ],
)
def test_only_broken_field_is_reset(name: str, value: Any, caplog: pytest.LogCaptureFixture) -> None:
    settings = parse_settings(saved(**{name: value}))

    default = Settings()
    for field in ("span", "custom", "units", "base", "items", "windows", "is_dark", "is_table"):
        assert getattr(settings, field) == getattr(default if field == name else CHANGED, field)

    assert [record.getMessage() for record in caplog.records] == [f"settings field reset: field={name}"]


@pytest.mark.parametrize(
    "custom",
    [
        ["2030-13-01", "2030-01-01"],
        ["2030-01-02", "2030-01-01"],
        ["1999-12-31", "2030-01-01"],
        ["2030-01-01"],
        [20300101, 20300102],
        "2030-01-01",
        7,
        None,
    ],
)
def test_custom_span_without_usable_dates_is_reset(custom: Any, caplog: pytest.LogCaptureFixture) -> None:
    settings = parse_settings(saved(custom=custom))

    assert (settings.span, settings.custom) == (Span.MONTH, None)
    assert settings.is_dark is True
    assert "settings field reset: field=span" in caplog.text
    # 保存されていた値は、ログに残さない
    assert "2030" not in caplog.text


def test_missing_field_is_reset(caplog: pytest.LogCaptureFixture) -> None:
    fields = json.loads(dump_settings(CHANGED))
    del fields["base"]

    assert parse_settings(json.dumps(fields)).base is ComparisonBase.PREVIOUS_YEAR
    assert "field=base" in caplog.text


@pytest.mark.parametrize(
    ("first", "last", "expected"),
    [
        ("2030-03-01", "2030-03-01", day("2030/03/01")),
        ("2027-12-31", "2028-02-29", days("2027/12/31", "2028/02/29")),
        ("2000-01-01", "2099-12-31", days("2000/01/01", "2099/12/31")),
    ],
)
def test_custom_period_includes_both_days(first: str, last: str, expected: Period) -> None:
    period = parse_custom_period(first, last)

    assert period == expected
    assert [value.isoformat() for value in days_of(period)] == [first, last]


@pytest.mark.parametrize(
    ("first", "last", "message"),
    [
        ("2030-03-02", "2030-03-01", "終了日は、開始日と同じ日か、それより後にしてください"),
        ("", "2030-03-01", "開始日と終了日の両方に、正しい日付を入力してください"),
        ("2030-03-01", "", "開始日と終了日の両方に、正しい日付を入力してください"),
        ("2030-02-29", "2030-03-01", "開始日と終了日の両方に、正しい日付を入力してください"),
        ("1999-12-31", "2030-03-01", "日付は、2000年から2099年までで入力してください"),
        ("2030-03-01", "2100-01-01", "日付は、2000年から2099年までで入力してください"),
    ],
)
def test_unusable_custom_period_is_explained(first: str, last: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_custom_period(first, last)
