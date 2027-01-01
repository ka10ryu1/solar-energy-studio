"""計測値の行のうち、どの形式にもある部分（日時と電力量）の読み取り。"""

from collections.abc import Sequence
from datetime import datetime

from solar_energy_studio.csv_files.content import Problems
from solar_energy_studio.csv_files.values import parse_datetime, parse_wh
from solar_energy_studio.models import Reading, Wh


class RowReader:
    """行を順に読み取り、誤りを一覧に加える。前の行と同じ日時も誤りとする。"""

    def __init__(self, problems: Problems, header: Sequence[str], start_name: str, item_names: Sequence[str]) -> None:
        """形式ごとの列の名前を受け取る。

        Args:
            problems: 見つけた誤りを加える一覧。
            header: 見出し。列の数を確かめるのに使う。
            start_name: 区間の始まりの列の名前。
            item_names: 電力量の列の名前。発電、消費、売電、買電の順。
        """
        self._problems = problems
        self._columns = len(header)
        self._start_name = start_name
        self._item_names = item_names
        self._lines: dict[datetime, int] = {}

    def has_all_columns(self, line: int, row: Sequence[str]) -> bool:
        """列の数が見出しと同じか。違えば、誤りを加える。"""
        if len(row) == self._columns:
            return True

        self._problems.add(line, f"列の数が違います（{self._columns} 列のところ、{len(row)} 列）")
        return False

    def read(self, line: int, start: str, energies: Sequence[str], interval_minutes: int | None) -> Reading | None:
        """日時と 4 項目の電力量を読み取る。誤りがあれば一覧に加え、None を返すことがある。

        Args:
            line: 行番号。
            start: 区間の始まり。
            energies: 電力量。`item_names` と同じ順。
            interval_minutes: 区間の長さ（分）。まだ分からなければ None とし、区切りに合うかを確かめない。
        """
        start_at = self._read_start(line, start, interval_minutes)
        values: list[Wh | None] = []
        for name, energy in zip(self._item_names, energies, strict=True):
            try:
                values.append(parse_wh(energy))
            except ValueError as error:
                self._problems.add(line, f"{name}：{error}")

        return Reading(start_at, *values) if start_at is not None and len(values) == len(self._item_names) else None

    def _read_start(self, line: int, text: str, interval_minutes: int | None) -> datetime | None:
        try:
            start_at = parse_datetime(text)
        except ValueError as error:
            self._problems.add(line, f"{self._start_name}：{error}")
            return None

        if interval_minutes is not None and start_at.minute % interval_minutes:
            self._problems.add(line, f"{self._start_name}：区間の長さ（{interval_minutes} 分）の区切りに合っていません")

        first_line = self._lines.setdefault(start_at, line)
        if first_line != line:
            self._problems.add(line, f"{self._start_name}：{first_line} 行目と同じ日時です")

        return start_at
