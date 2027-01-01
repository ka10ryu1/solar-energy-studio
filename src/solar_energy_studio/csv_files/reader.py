"""CSV のファイルを開き、見出しから形式を見分けて読み取る。"""

import csv
import io
from collections.abc import Iterator, Sequence

from solar_energy_studio.csv_files import standard, totals
from solar_energy_studio.csv_files.content import CsvContent, CsvError, Problems, file_error


def read_csv(content: bytes) -> CsvContent:
    """ファイルの中身を読み取る。

    Raises:
        CsvError: 対応していない形式の場合や、誤りのある行が 1 つでもある場合。
    """
    problems = Problems()
    rows = _split_rows(_decode(content), problems)
    _, header = next(rows, (0, None))
    if header is None:
        problems.raise_if_any()
        raise file_error("ファイルが空です")

    if tuple(header) != standard.HEADER:
        raise _unknown_header(header)

    return standard.read_rows(rows, problems)


def ends_with_newline(content: bytes) -> bool:
    """最後の行が改行で終わっているか。終わっていなければ、行の途中で切れている可能性がある。"""
    return content.endswith((b"\n", b"\r"))


def _decode(content: bytes) -> str:
    # CP932 では、UTF-8 の日本語の一部もエラーにならずに化けるため、UTF-8 を先に試す
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue

    raise file_error(
        "文字コードを読み取れません。UTF-8 か Shift_JIS（CP932）の CSV を選んでください。"
        "ファイルが壊れている可能性もあります"
    )


def _split_rows(text: str, problems: Problems) -> Iterator[tuple[int, list[str]]]:
    """空の行を除いて、行番号と列の値を返す。引用符が壊れていたら、誤りを加えて終わる。"""
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        for row in reader:
            if row:
                yield reader.line_num, row

    except csv.Error:
        problems.add(reader.line_num, '引用符（"）の使い方か、列の長さが正しくないため、この行から後を読み取れません')


def _unknown_header(header: Sequence[str]) -> CsvError:
    if totals.is_totals_header(header):
        return file_error("集計結果の CSV は取り込めません。書き出しのときに「計測値」を選んだ CSV を選んでください")

    missing = [name for name in standard.HEADER if name not in header]
    if 0 < len(missing) < len(standard.HEADER):
        return file_error(f"見出しに、必要な列がありません：{'、'.join(missing)}")

    return file_error(
        "対応していない形式です。1 行目の見出しが、このアプリの標準形式（計測値の書き出しと同じ形）と違います。"
        "UTF-8 か Shift_JIS（CP932）以外の文字コードでも、見出しを読み取れません"
    )
