"""アプリ標準の計測値の CSV。書き出したファイルは、そのまま取り込み直せる。

仕様は docs/architecture.md の「標準の CSV 形式」にある。
"""

import re
from collections.abc import Iterable, Sequence
from datetime import datetime

from solar_energy_studio.csv_files.content import CsvContent, Problems, file_error
from solar_energy_studio.csv_files.values import encode_csv, format_datetime, format_wh, parse_datetime, parse_wh
from solar_energy_studio.models import SOURCE_LABELS, Item, Reading, SourceKind, Wh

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
    reader = _RowReader(problems)
    readings = [reading for line, row in rows if (reading := reader.read(line, row)) is not None]
    problems.raise_if_any()
    if reader.kind is None or reader.minutes is None:
        raise file_error("見出しだけで、計測値の行がありません")

    return CsvContent(FORMAT, reader.kind, reader.minutes, tuple(readings))


class _RowReader:
    """行を順に読み取り、前の行との食い違いも調べる。"""

    def __init__(self, problems: Problems) -> None:
        self.kind: SourceKind | None = None
        self.minutes: int | None = None
        self._problems = problems
        self._lines: dict[datetime, int] = {}

    def read(self, line: int, row: Sequence[str]) -> Reading | None:
        """1 行を読み取る。誤りがあれば一覧に加え、None を返すことがある。"""
        if len(row) != len(HEADER):
            self._problems.add(line, f"列の数が違います（{len(HEADER)} 列のところ、{len(row)} 列）")
            return None

        kind, start, minutes, *energies = row
        self._read_kind(line, kind)
        self._read_minutes(line, minutes)
        start_at = self._read_start(line, start)
        values: list[Wh | None] = []
        for name, energy in zip(_ITEMS.values(), energies, strict=True):
            try:
                values.append(parse_wh(energy))
            except ValueError as error:
                self._problems.add(line, f"{name}：{error}")

        return Reading(start_at, *values) if start_at is not None and len(values) == len(_ITEMS) else None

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

    def _read_start(self, line: int, text: str) -> datetime | None:
        try:
            start_at = parse_datetime(text)
        except ValueError as error:
            self._problems.add(line, f"{_START}：{error}")
            return None

        if self.minutes is not None and start_at.minute % self.minutes:
            self._problems.add(line, f"{_START}：区間の長さ（{self.minutes} 分）の区切りに合っていません")

        first_line = self._lines.setdefault(start_at, line)
        if first_line != line:
            self._problems.add(line, f"{_START}：{first_line} 行目と同じ日時です")

        return start_at
