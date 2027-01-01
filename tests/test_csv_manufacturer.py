"""メーカー形式の CSV の読み取りのテスト。値はすべて架空。期待値は、docs/data-sources.md の仕様から手で決める。"""

from datetime import timedelta

import pytest
from csv_helpers import MANUFACTURER_HEADER as HEADER
from csv_helpers import manufacturer_file as file_of
from csv_helpers import problems
from storage_helpers import Row, jst, to_rows

from solar_energy_studio.csv_files.content import CsvError
from solar_energy_studio.csv_files.reader import read_csv
from solar_energy_studio.models import SourceKind

FIRST = "2030/01/01 10:00,3.00,0.50,1.00,0.00"
SECOND = "2030/01/01 11:00,3.20,0.60,2.60,0.00"
LAST = "2030/01/01 20:00,0.00,0.80,0.00,0.10"
ROWS: list[Row] = [
    ("2030/01/01 10:00", 3000, 500, 1000, 0),
    ("2030/01/01 11:00", 3200, 600, 2600, 0),
    ("2030/01/01 20:00", 0, 800, 0, 100),
]


def test_file_is_read_as_actual_hourly_data() -> None:
    content = read_csv(file_of(FIRST, SECOND, LAST))

    assert (content.format, content.source_kind, content.interval_minutes) == ("manufacturer", SourceKind.ACTUAL, 60)
    # 抜けている 12:00〜19:00 の行は補わない
    assert to_rows(content.readings) == ROWS
    assert content.readings[0].start_at == jst("2030/01/01 10:00")
    assert content.readings[0].start_at.utcoffset() == timedelta(hours=9)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_encodings_and_newlines(encoding: str, newline: str) -> None:
    text = newline.join([HEADER, FIRST, SECOND, LAST, ""])

    assert to_rows(read_csv(text.encode(encoding)).readings) == ROWS


def test_file_saved_by_spreadsheet_is_read() -> None:
    text = f"{HEADER}\r\n2030/1/1 9:00,3,0.5,1,0\r\n\r\n"

    assert to_rows(read_csv(text.encode("cp932")).readings) == [("2030/01/01 09:00", 3000, 500, 1000, 0)]


def test_blank_is_missing_and_not_zero() -> None:
    content = read_csv(file_of("2030/01/01 10:00,0.00,,0.00,0.10", "2030/01/01 11:00,,,,"))

    assert to_rows(content.readings) == [
        ("2030/01/01 10:00", 0, None, 0, 100),
        ("2030/01/01 11:00", None, None, None, None),
    ]


def test_year_of_hours_is_read() -> None:
    start = jst("2030/01/01 00:00")
    lines = [f"{start + timedelta(hours=i):%Y/%m/%d %H:%M},0.01,0.02,0.03,0.04" for i in range(8760)]

    readings = read_csv(file_of(*lines)).readings

    assert len(readings) == 8760
    assert to_rows(readings[-1:]) == [("2030/12/31 23:00", 10, 20, 30, 40)]


MISSING = "見出しに、必要な列がありません："
DIFFERENT = "対応していない形式です。見出しがメーカーのアプリの形式と違います（列が多いか、並び順が違います）"


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        ("データ日時,発電量(kwh),消費量(kwh),売電量(kwh)", f"{MISSING}買電量(kwh)（"),
        ("データ日時,太陽光(kwh),消費量(kwh),売電量(kwh),買電量(kwh)", f"{MISSING}発電量(kwh)（"),
        # 大文字と小文字、単位、空白の違い
        (
            "データ日時,発電量(kWh),消費量(kWh),売電量(kWh),買電量(kWh)",
            f"{MISSING}発電量(kwh)、消費量(kwh)、売電量(kwh)、買電量(kwh)（メーカーのアプリの形式と比べました。",
        ),
        ("データ日時,発電量(wh),消費量(kwh),売電量(kwh),買電量(kwh)", f"{MISSING}発電量(kwh)（"),
        ("データ日時,発電量(kwh),消費量(kwh),売電量(kwh), 買電量(kwh)", f"{MISSING}買電量(kwh)（"),
        ("発電量(kwh),消費量(kwh),売電量(kwh),買電量(kwh)", f"{MISSING}データ日時（"),
        (f"{HEADER},充電量(kwh)", DIFFERENT),
        (f"{HEADER},", DIFFERENT),
        ("データ日時,発電量(kwh),消費量(kwh),買電量(kwh),売電量(kwh)", DIFFERENT),
    ],
)
def test_different_header_is_rejected(header: str, reason: str) -> None:
    # 見出しの違いだけで断ることを確かめるため、行の列の数は見出しに合わせる
    row = ",".join(["2030/01/01 10:00", *["1.00"] * header.count(",")])

    ((line, found),) = problems(file_of(row, header=header))

    assert line is None
    assert found.startswith(reason)


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("2030/01/01 11:00,0.00,0.00,0.00", "列の数が違います（5 列のところ、4 列）"),
        ("2030/01/01 11:00,0.00,0.00,0.00,0.00,", "列の数が違います（5 列のところ、6 列）"),
        ("2030/01/01 11:00,0.00,0.00,-0.01,0.00", "売電量(kwh)：負の値は取り込めません"),
        *(
            (
                f"2030/01/01 11:00,0.00,0.00,0.00,{text}",
                "買電量(kwh)：数値として読み取れません（使えるのは、半角の数字と小数点だけです）",
            )
            for text in ("-", "--", "*", "N/A", "欠測", '"1,234.00"', "１.５", " ")
        ),
        ("2030/01/01 10:30,0.00,0.00,0.00,0.00", "データ日時：区間の長さ（60 分）の区切りに合っていません"),
        ("2030/01/01 10:00,0.00,0.00,0.00,0.00", "データ日時：2 行目と同じ日時です"),
        ("2030/01/01 24:00,0.00,0.00,0.00,0.00", "データ日時：存在しない日時です"),
        ("2030-01-01 11:00,0.00,0.00,0.00,0.00", "データ日時：「2030/01/01 10:00」の形で書いてください"),
        (",0.00,0.00,0.00,0.00", "データ日時：「2030/01/01 10:00」の形で書いてください"),
        ("合計,0.00,0.00,0.00,0.00", "データ日時：「2030/01/01 10:00」の形で書いてください"),
    ],
)
def test_invalid_row_is_rejected(line: str, reason: str) -> None:
    assert problems(file_of(FIRST, line)) == [(3, reason)]


def test_problems_do_not_contain_file_contents() -> None:
    with pytest.raises(CsvError) as raised:
        read_csv(file_of("9876/54/32 10:98,-43.21,4.3e2,0.98765,秘密"))

    text = f"{raised.value} {raised.value.problems}"
    assert raised.value.total == 5
    assert not [part for part in ("秘密", "9876", "43.21", "4.3e2") if part in text]


def test_half_hourly_file_is_rejected() -> None:
    lines = [f"2030/01/01 {hour}:{minute},0.00,0.10,0.00,0.10" for hour in (10, 11) for minute in ("00", "30")]

    assert [line for line, _ in problems(file_of(*lines))] == [3, 5]


@pytest.mark.parametrize(
    "starts",
    [
        # 1 日ごとと、2 時間ごと
        ["2030/01/01 00:00", "2030/01/02 00:00", "2030/01/03 00:00"],
        ["2030/01/01 04:00", "2030/01/01 02:00", "2030/01/01 00:00"],
        ["2030/01/01 00:00", "2030/01/01 02:00"],
    ],
)
def test_file_without_consecutive_hours_is_rejected(starts: list[str]) -> None:
    assert problems(file_of(*(f"{start},1.00,1.00,1.00,1.00" for start in starts))) == [
        (None, "1 時間続きの行が 1 つもないため、1 時間ごとの値か確かめられません")
    ]


def test_order_of_rows_does_not_matter() -> None:
    assert to_rows(read_csv(file_of(LAST, SECOND, FIRST)).readings) == ROWS[::-1]


def test_single_row_is_accepted() -> None:
    assert to_rows(read_csv(file_of(FIRST)).readings) == ROWS[:1]


def test_header_only_file_is_rejected() -> None:
    assert problems(file_of()) == [(None, "見出しだけで、計測値の行がありません")]


@pytest.mark.parametrize("cut", ["2030/01/01 11:", "2030/01/01 11:00,3.20,0.60,2.60", SECOND[:-2]])
def test_file_cut_in_the_middle_is_rejected(cut: str) -> None:
    content = file_of(FIRST, cut).removesuffix(b"\n")

    assert [line for line, _ in problems(content)] == [3]


def test_cut_header_is_rejected() -> None:
    ((line, reason),) = problems(HEADER[:-3].encode("utf-8-sig"))

    assert line is None
    assert reason.startswith(f"{MISSING}買電量(kwh)（")
