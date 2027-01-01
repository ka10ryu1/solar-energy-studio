"""CSV のテストで共有する、架空のファイルを作る関数と、誤りの確認。"""

import pytest

from solar_energy_studio.csv_files.content import CsvError
from solar_energy_studio.csv_files.reader import read_csv

MANUFACTURER_HEADER = "データ日時,発電量(kwh),消費量(kwh),売電量(kwh),買電量(kwh)"


def manufacturer_file(*lines: str, header: str = MANUFACTURER_HEADER) -> bytes:
    """メーカーのアプリが書き出すファイルと同じ、BOM 付き UTF-8・LF で返す。"""
    return "".join(f"{line}\n" for line in (header, *lines)).encode("utf-8-sig")


def problems(content: bytes) -> list[tuple[int | None, str]]:
    """読み取りに失敗することを確かめ、見つかった誤りの行番号と理由を返す。"""
    with pytest.raises(CsvError) as raised:
        read_csv(content)

    assert raised.value.total == len(raised.value.problems)
    return [(problem.line, problem.reason) for problem in raised.value.problems]
