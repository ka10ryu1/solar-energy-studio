"""CSV の読み取りと書き出しのテスト。値はすべて架空。期待値は、docs/architecture.md の仕様から手で決める。"""

import csv
import io
from datetime import timedelta
from pathlib import Path

import pytest
from analytics_helpers import data, days
from storage_helpers import Row, jst, reading, to_rows

from solar_energy_studio.analytics.periods import Period, Unit
from solar_energy_studio.analytics.totals import EnergyData, aggregate
from solar_energy_studio.csv_files.content import MAX_LISTED_PROBLEMS, CsvError
from solar_energy_studio.csv_files.reader import ends_with_newline, read_csv
from solar_energy_studio.csv_files.standard import write_readings
from solar_energy_studio.csv_files.totals import write_totals
from solar_energy_studio.gui.selection import ITEMS
from solar_energy_studio.models import SourceKind

HEADER = "計測元,開始日時(日本時間),区間(分),発電量(kWh),消費量(kWh),売電量(kWh),買電量(kWh)"
FIRST = "架空データ,2030/01/01 10:00,60,3.00,0.50,1.00,0.00"
SECOND = "架空データ,2030/01/01 11:00,60,,0.60,2.60,0.00"
ROWS: list[Row] = [
    ("2030/01/01 10:00", 3000, 500, 1000, 0),
    ("2030/01/01 11:00", None, 600, 2600, 0),
]
MAX_WH = 9223372036854775807


def file_of(*lines: str) -> bytes:
    return "".join(f"{line}\n" for line in (HEADER, *lines)).encode()


def problems(content: bytes) -> list[tuple[int | None, str]]:
    with pytest.raises(CsvError) as raised:
        read_csv(content)

    assert raised.value.total == len(raised.value.problems)
    return [(problem.line, problem.reason) for problem in raised.value.problems]


def test_standard_file_is_read() -> None:
    content = read_csv(file_of(FIRST, SECOND))

    assert (content.format, content.source_kind, content.interval_minutes) == ("standard", SourceKind.DEMO, 60)
    assert to_rows(content.readings) == ROWS
    # 日本時間の区間の始まり
    assert content.readings[0].start_at.utcoffset() == timedelta(hours=9)


def test_actual_data_is_told_by_column() -> None:
    assert read_csv(file_of(FIRST.replace("架空", "実"))).source_kind is SourceKind.ACTUAL


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_encodings_and_newlines(encoding: str, newline: str) -> None:
    text = newline.join([HEADER, FIRST, SECOND, ""])

    assert to_rows(read_csv(text.encode(encoding)).readings) == ROWS


def test_file_saved_by_spreadsheet_is_read() -> None:
    """表計算ソフトで保存し直すと、日時の 0 埋めと小数の末尾の 0 が消え、空の行が付くことがある。"""
    text = f"{HEADER}\r\n架空データ,2030/1/1 9:00,60,3,0.5,1,0\r\n\r\n"

    assert to_rows(read_csv(text.encode("cp932")).readings) == [("2030/01/01 09:00", 3000, 500, 1000, 0)]


@pytest.mark.parametrize(
    ("text", "wh"),
    [
        ("0", 0),
        ("0.00", 0),
        ("0.01", 10),
        ("0.001", 1),
        # 2 進の小数では 0.29 * 1000 = 290.0 ちょうどにならない
        ("0.29", 290),
        ("1.005", 1005),
        ("1.2300000", 1230),
        ("007.5", 7500),
        ("9223372036854775.807", MAX_WH),
    ],
)
def test_kwh_is_converted_exactly(text: str, wh: int) -> None:
    (row,) = to_rows(read_csv(file_of(f"架空データ,2030/01/01 10:00,60,{text},,,")).readings)

    assert row == ("2030/01/01 10:00", wh, None, None, None)


NOT_NUMBER = "数値として読み取れません（使えるのは、半角の数字と小数点だけです）"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("-0.01", "負の値は取り込めません"),
        ("0.0005", "0.001 kWh（1 Wh）より細かい値は取り込めません"),
        ("9223372036854775.808", "値が大きすぎます"),
        ("1" * 5000, "値が大きすぎます"),
        *(
            (text, NOT_NUMBER)
            for text in (
                "NaN",
                "inf",
                "1e3",
                "1E-2",
                '"1,234.00"',
                "１.５",
                "٣",  # アラビア文字の数字。Python の int は受け付ける
                "1_000",
                "+1",
                ".5",
                "5.",
                " 1.00",
                "0x10",
                "欠測",
                "=1+1",
            )
        ),
    ],
)
def test_invalid_energy_is_rejected(text: str, reason: str) -> None:
    assert problems(file_of(FIRST, f"架空データ,2030/01/01 11:00,60,0.00,{text},0.00,0.00")) == [
        (3, f"消費量(kWh)：{reason}")
    ]


FORMAT = "「2030/01/01 10:00」の形で書いてください"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", FORMAT),
        ("2030-01-01 11:00", FORMAT),
        ("2030/01/01 11:00:00", FORMAT),
        ("2030/01/01", FORMAT),
        ("２０３０/01/01 11:00", FORMAT),
        ("2030/02/29 11:00", "存在しない日時です"),
        ("2030/01/01 24:00", "存在しない日時です"),
        ("0000/01/01 11:00", "存在しない日時です"),
        ("1999/12/31 23:00", "2000年から2099年までの日時だけを取り込めます"),
        ("2100/01/01 00:00", "2000年から2099年までの日時だけを取り込めます"),
        ("2030/01/01 11:30", "区間の長さ（60 分）の区切りに合っていません"),
        ("2030/01/01 10:00", "2 行目と同じ日時です"),
        ("2030/1/1 10:00", "2 行目と同じ日時です"),
    ],
)
def test_invalid_start_is_rejected(text: str, reason: str) -> None:
    assert problems(file_of(FIRST, f"架空データ,{text},60,0.00,0.00,0.00,0.00")) == [
        (3, f"開始日時(日本時間)：{reason}")
    ]


def test_first_and_last_dates_are_accepted() -> None:
    content = read_csv(file_of("架空データ,2000/01/01 00:00,30,,,,", "架空データ,2099/12/31 23:30,30,,,,"))

    assert [r.start_at for r in content.readings] == [jst("2000/01/01 00:00"), jst("2099/12/31 23:30")]
    assert content.interval_minutes == 30


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("架空データ,2030/01/01 11:00,60,0.00,0.00,0.00", "列の数が違います（7 列のところ、6 列）"),
        ("架空データ,2030/01/01 11:00,60,0.00,0.00,0.00,0.00,", "列の数が違います（7 列のところ、8 列）"),
        ("実データ,2030/01/01 11:00,60,,,,", "計測元：実データと架空データが、1 つのファイルに混ざっています"),
        ("発電所,2030/01/01 11:00,60,,,,", "計測元：「実データ」か「架空データ」と書いてください"),
        ("架空データ,2030/01/01 11:00,30,,,,", "区間(分)：前の行と違う長さが混ざっています"),
        *(
            (
                f"架空データ,2030/01/01 11:00,{minutes},,,,",
                "区間(分)：60 を割り切る分数（60、30 など）を、半角の数字で書いてください",
            )
            for minutes in ("", "0", "45", "120", "６０", "60.0", "-60")
        ),
    ],
)
def test_invalid_row_is_rejected(line: str, reason: str) -> None:
    assert problems(file_of(FIRST, line)) == [(3, reason)]


def test_all_problems_are_listed_with_their_lines() -> None:
    content = file_of(FIRST, "架空データ,2030/01/01 11:30,60,-1,x,,", "", SECOND, SECOND)

    assert problems(content) == [
        (3, "開始日時(日本時間)：区間の長さ（60 分）の区切りに合っていません"),
        (3, "発電量(kWh)：負の値は取り込めません"),
        (3, f"消費量(kWh)：{NOT_NUMBER}"),
        (6, "開始日時(日本時間)：5 行目と同じ日時です"),
    ]


def test_long_list_is_cut_with_total() -> None:
    with pytest.raises(CsvError) as raised:
        read_csv(file_of(*(["x"] * (MAX_LISTED_PROBLEMS + 5))))

    assert (len(raised.value.problems), raised.value.total) == (MAX_LISTED_PROBLEMS, MAX_LISTED_PROBLEMS + 5)
    assert raised.value.problems[-1].line == MAX_LISTED_PROBLEMS + 1


def test_problems_do_not_contain_file_contents() -> None:
    with pytest.raises(CsvError) as raised:
        read_csv(file_of("秘密,9876/54/32 10:98,765,-43.21,4.3e2,0.98765,秘密"))

    text = f"{raised.value} {raised.value.problems}"
    assert raised.value.total == 7
    assert not [part for part in ("秘密", "9876", "765", "43.21", "4.3e2") if part in text]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "ファイルが空です"),
        (b"\xef\xbb\xbf\r\n", "ファイルが空です"),
        (file_of(), "見出しだけで、計測値の行がありません"),
        (f"{HEADER},備考\n".encode(), "対応していない形式です"),
        ("データ日時,発電量(kwh)\n2030/01/01 10:00,3.00\n".encode(), "対応していない形式です"),
        # 見出しのないファイル
        (f"{FIRST}\n".encode(), "対応していない形式です"),
        (f"{HEADER}\n{FIRST}\n".encode("utf-16"), "文字コードを読み取れません"),
        (
            HEADER.replace(",区間(分)", "").replace(",買電量(kWh)", "").encode(),
            "見出しに、必要な列がありません：区間(分)、買電量(kWh)",
        ),
        # CP932 にも UTF-8 にもないバイト
        (file_of(FIRST) + b"\x81\x20", "文字コードを読み取れません"),
    ],
)
def test_unreadable_file_is_rejected(content: bytes, reason: str) -> None:
    ((line, found),) = problems(content)

    assert line is None
    assert found.startswith(reason)


def test_broken_quotes_are_rejected() -> None:
    assert problems(file_of(FIRST, '架空データ,"2030/01/01 11:00,60,,,,', SECOND)) == [
        (4, '引用符（"）の使い方か、列の長さが正しくないため、この行から後を読み取れません')
    ]
    assert [line for line, _ in problems(b'"' + file_of(FIRST))] == [2]


@pytest.mark.parametrize(
    "cut",
    [
        len("架空データ,2030/01/01 11:00,60,,0.60,2.60"),
        len("架空データ,2030/01/01 11:"),
        len("架空データ,2030/01/01 11:00,60,,0.60,2.60,0."),
    ],
)
def test_file_cut_in_the_middle_is_rejected(cut: int) -> None:
    assert [line for line, _ in problems(file_of(FIRST) + SECOND[:cut].encode())] == [3]


@pytest.mark.parametrize(("content", "expected"), [(b"a\n", True), (b"a\r\n", True), (b"a", False), (b"", False)])
def test_missing_last_newline_is_found(content: bytes, expected: bool) -> None:
    assert ends_with_newline(content) is expected


def test_readings_are_written_in_standard_format() -> None:
    content = write_readings(
        SourceKind.ACTUAL,
        30,
        [
            reading(("2030/01/01 10:00", 3000, 0, 1234, None)),
            reading(("2030/01/01 10:30", 1, 50, 1230, MAX_WH)),
            reading(("2030/01/01 11:00", None, None, None, None)),
        ],
    )

    # 表計算ソフトで文字化けしないよう、BOM で始める
    assert content.startswith(b"\xef\xbb\xbf")
    assert content.decode("utf-8-sig").split("\r\n") == [
        HEADER,
        "実データ,2030/01/01 10:00,30,3.00,0.00,1.234,",
        "実データ,2030/01/01 10:30,30,0.001,0.05,1.23,9223372036854775.807",
        "実データ,2030/01/01 11:00,30,,,,",
        "",
    ]


def test_sample_file_is_readable_demo_data() -> None:
    content = read_csv((Path(__file__).parent / "fixtures" / "sample.csv").read_bytes())

    assert content.source_kind is SourceKind.DEMO
    assert len(content.readings) == 7 * 24
    assert any(r.generation_wh is None for r in content.readings)


def totals_file(values: EnergyData, unit: Unit, period: Period) -> list[dict[str, str]]:
    content = write_totals(SourceKind.DEMO, unit, {item: aggregate(values, item, unit, period) for item in ITEMS})
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))


@pytest.fixture
def two_days() -> EnergyData:
    """1/1 は 24 時間そろい、1/2 は 0 時から 9 時までの 10 時間で、0 時の消費だけが欠損。1/2 の 9 時で終わる。"""
    first = [reading((f"2030/01/01 {hour:02}:00", 300, 500, 100, 400)) for hour in range(24)]
    second = [reading((f"2030/01/02 {hour:02}:00", 1, None if hour == 0 else 500, 0, 0)) for hour in range(10)]
    return data(first, second)


def test_totals_tell_complete_partial_missing_and_estimated(two_days: EnergyData) -> None:
    complete, partial, no_data = totals_file(two_days, Unit.DAY, days("2030/01/01", "2030/01/03"))

    assert list(complete.items())[:9] == [
        ("計測元", "架空データ"),
        ("集計単位", "1日ごと"),
        ("期間の始まり(日本時間)", "2030/01/01 00:00"),
        ("期間の終わり(日本時間)", "2030/01/02 00:00"),
        ("期間の状態", "全体"),
        ("期間の全体(時間)", "24"),
        ("発電量(kWh)", "7.20"),
        ("発電量の状態", "揃っている"),
        ("発電量のデータがある時間", "24"),
    ]
    # 毎時 300 + 400 - 500 - 100 = 100 Wh の充電
    assert (complete["充電量【推計】(kWh)"], complete["放電量【推計】(kWh)"]) == ("2.40", "0.00")

    def values(row: dict[str, str], name: str) -> tuple[str, str, str]:
        return row[f"{name}(kWh)"], row[f"{name}の状態"], row[f"{name}のデータがある時間"]

    assert partial["期間の状態"] == "途中"
    # 途中の期間でも、データの範囲の中が揃っていることと、欠けていることを区別する
    assert values(partial, "発電量") == ("0.01", "揃っている", "10")
    assert values(partial, "消費量") == ("4.50", "一部欠損", "9")
    assert values(partial, "放電量【推計】") == ("4.491", "一部算出不能", "9")
    assert no_data["期間の状態"] == "途中"
    assert values(no_data, "発電量") == ("", "データなし", "0")
    assert values(no_data, "充電量【推計】") == ("", "データなし", "0")


def test_totals_of_missing_values_are_blank(two_days: EnergyData) -> None:
    midnight = totals_file(two_days, Unit.HOUR, days("2030/01/02", "2030/01/02"))[0]

    assert (midnight["消費量(kWh)"], midnight["消費量の状態"]) == ("", "欠損")
    assert (midnight["充電量【推計】(kWh)"], midnight["充電量【推計】の状態"]) == ("", "算出不能")
    assert midnight["発電量(kWh)"] == "0.001"


def test_period_cut_by_selection_is_partial(two_days: EnergyData) -> None:
    (week,) = totals_file(two_days, Unit.WEEK, days("2030/01/01", "2030/01/01"))

    # 2030/1/1 は火曜。週の始まりは 2029/12/31
    assert (week["期間の始まり(日本時間)"], week["期間の状態"]) == ("2029/12/31 00:00", "途中")
    assert (week["期間の全体(時間)"], week["発電量のデータがある時間"]) == ("168", "24")


def test_totals_with_30_minute_intervals_count_hours() -> None:
    values = data([reading(("2030/01/01 00:30", 300, 500, 100, 400))], interval_minutes=30)
    (row, *_) = totals_file(values, Unit.HOUR, days("2030/01/01", "2030/01/01"))

    assert [value for name, value in row.items() if name.endswith("時間")] == ["0.5"] * 6


def test_totals_file_cannot_be_imported(two_days: EnergyData) -> None:
    period = days("2030/01/01", "2030/01/03")
    content = write_totals(
        SourceKind.DEMO, Unit.DAY, {item: aggregate(two_days, item, Unit.DAY, period) for item in ITEMS}
    )

    ((_, reason),) = problems(content)

    assert reason.startswith("集計結果の CSV は取り込めません。")


def test_no_cell_can_run_as_formula(two_days: EnergyData) -> None:
    period = days("2029/12/01", "2030/01/03")
    files = [
        write_readings(SourceKind.ACTUAL, 60, [reading(ROWS[0]), reading(ROWS[1])]),
        *(
            write_totals(SourceKind.DEMO, unit, {item: aggregate(two_days, item, unit, period) for item in ITEMS})
            for unit in Unit
        ),
    ]
    cells = [cell for file in files for row in csv.reader(io.StringIO(file.decode("utf-8-sig"))) for cell in row]

    assert cells
    # 日本語の環境では、全角の記号も数式とみなされうる（OWASP の CSV Injection）
    assert not [cell for cell in cells if cell.startswith(tuple("=+-@\t\r\n＝＋－＠"))]
