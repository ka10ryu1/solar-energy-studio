"""アプリ標準の計測値の CSV。書き出したファイルは、そのまま取り込み直せる。

仕様は docs/architecture.md の「標準の CSV 形式」にある。
"""

import re
from collections.abc import Iterable, Sequence

from solar_energy_studio.csv_files.content import CsvContent, Problems, file_error
from solar_energy_studio.csv_files.rows import RowReader
from solar_energy_studio.csv_files.values import encode_csv, format_datetime, format_wh
from solar_energy_studio.models import SOURCE_LABELS, Item, Reading, SourceKind

FORMAT = "standard"

_KIND, _START, _INTERVAL = "計測元", "開始日時(日本時間)", "区間(分)"
_ITEMS = {
    Item.GENERATION: "発電量(kWh)",
    Item.CONSUMPTION: "消費量(kWh)",
    Item.SELL: "売電量(kWh)",
    Item.BUY: "買電量(kWh)",
}
HEADER = (_KIND, _START, _INTERVAL, *_ITEMS.values())

_KINDS = {label: kind for kind, label in SOURCE_LABELS.items()}
_MINUTES = re.compile(r"[0-9]{1,2}")


def write_readings(kind: SourceKind, interval_minutes: int, readings: Iterable[Reading]) -> bytes:
    """計測値を書き出す。4 項目とも欠損の行も残す。"""
    label, minutes = SOURCE_LABELS[kind], str(interval_minutes)
    return encode_csv(
        HEADER,
        (
            [label, format_datetime(reading.start_at), minutes, *(format_wh(reading.energy(item)) for item in _ITEMS)]
            for reading in readings
        ),
    )


def read_rows(rows: Iterable[tuple[int, Sequence[str]]], problems: Problems) -> CsvContent:
    """見出しより後の行を読み取る。

    Args:
        rows: 行番号と、列の値。
        problems: 読み取りの前に見つかった誤りを含む一覧。見つけた誤りを加える。

    Raises:
        CsvError: 誤りが 1 つでもある場合や、行がない場合。
    """
    reader = _StandardRowReader(problems)
    readings = [reading for line, row in rows if (reading := reader.read(line, row)) is not None]
    problems.raise_if_any()
    if reader.kind is None or reader.minutes is None:
        raise file_error("見出しだけで、計測値の行がありません")

    return CsvContent(FORMAT, reader.kind, reader.minutes, tuple(readings))


class _StandardRowReader:
    """行を順に読み取る。計測元と区間の長さは、前の行との食い違いも調べる。"""

    def __init__(self, problems: Problems) -> None:
        self.kind: SourceKind | None = None
        self.minutes: int | None = None
        self._problems = problems
        self._rows = RowReader(problems, HEADER, _START, tuple(_ITEMS.values()))

    def read(self, line: int, row: Sequence[str]) -> Reading | None:
        """1 行を読み取る。誤りがあれば一覧に加え、None を返すことがある。"""
        if not self._rows.has_all_columns(line, row):
            return None

        kind, start, minutes, *energies = row
        self._read_kind(line, kind)
        self._read_minutes(line, minutes)
        return self._rows.read(line, start, energies, self.minutes)

    def _read_kind(self, line: int, text: str) -> None:
        kind = _KINDS.get(text)
        if kind is None:
            self._problems.add(line, f"{_KIND}：{'か'.join(f'「{label}」' for label in _KINDS)}と書いてください")
        elif self.kind is None:
            self.kind = kind
        elif kind is not self.kind:
            self._problems.add(line, f"{_KIND}：実データと架空データが、1 つのファイルに混ざっています")

    def _read_minutes(self, line: int, text: str) -> None:
        minutes = int(text) if _MINUTES.fullmatch(text) else 0
        if minutes == 0 or 60 % minutes:
            self._problems.add(line, f"{_INTERVAL}：60 を割り切る分数（60、30 など）を、半角の数字で書いてください")
        elif self.minutes is None:
            self.minutes = minutes
        elif minutes != self.minutes:
            self._problems.add(line, f"{_INTERVAL}：前の行と違う長さが混ざっています")
