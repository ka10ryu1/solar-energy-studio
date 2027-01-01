"""設備のメーカーのアプリから書き出した CSV。読み取りだけを行う。

仕様は docs/data-sources.md の「CSV の仕様」にある。
"""

from collections.abc import Iterable, Sequence
from datetime import timedelta
from itertools import pairwise

from solar_energy_studio.csv_files.content import CsvContent, Problems, file_error
from solar_energy_studio.csv_files.rows import RowReader
from solar_energy_studio.models import SourceKind

# 取り込みの記録に残す名前。メーカーの名前は書かない
FORMAT = "manufacturer"

_START = "データ日時"
# 発電、消費、売電、買電の順。単位は、標準形式の kWh と違い、kwh と書かれている
_ITEMS = ("発電量(kwh)", "消費量(kwh)", "売電量(kwh)", "買電量(kwh)")
HEADER = (_START, *_ITEMS)

# 区間の長さの列はない。1 時間おきの行が並ぶことを、実際に書き出したファイルで確かめた
_INTERVAL_MINUTES = 60


def read_rows(rows: Iterable[tuple[int, Sequence[str]]], problems: Problems) -> CsvContent:
    """見出しより後の行を読み取る。取り込み先は、必ず実データとする。

    Args:
        rows: 行番号と、列の値。
        problems: 読み取りの前に見つかった誤りを含む一覧。見つけた誤りを加える。

    Raises:
        CsvError: 誤りが 1 つでもある場合や、行がない場合、1 時間ごとの値と確かめられない場合。
    """
    reader = RowReader(problems, HEADER, _START, _ITEMS)
    readings = [
        reading
        for line, row in rows
        if reader.has_all_columns(line, row)
        and (reading := reader.read(line, row[0], row[1:], _INTERVAL_MINUTES)) is not None
    ]
    problems.raise_if_any()
    if not readings:
        raise file_error("見出しだけで、計測値の行がありません")

    # 1 日ごとなどの値に変わっていても、見出しと時刻の区切りだけでは気付けず、1 時間の値として保存してしまう。
    # 行の抜けは欠損として扱うため、間隔がそろっていることまでは求めない
    starts = sorted(reading.start_at for reading in readings)
    interval = timedelta(minutes=_INTERVAL_MINUTES)
    if len(starts) > 1 and all(after - before != interval for before, after in pairwise(starts)):
        raise file_error("1 時間続きの行が 1 つもないため、1 時間ごとの値か確かめられません")

    return CsvContent(FORMAT, SourceKind.ACTUAL, _INTERVAL_MINUTES, tuple(readings))
