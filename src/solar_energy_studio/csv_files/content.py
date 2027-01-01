"""CSV から読み取った内容と、見つかった誤り。どの形式の読み取りでも共通に使う。"""

from dataclasses import dataclass

from solar_energy_studio.models import Reading, SourceKind

# 誤りの一覧に出す数。1 つの原因で全部の行が誤りになることがあり、すべて並べても読めない
MAX_LISTED_PROBLEMS = 20


@dataclass(frozen=True, slots=True)
class CsvContent:
    """1 ファイルの内容。

    Attributes:
        format: 形式の名前。取り込みの記録に残す。
        source_kind: 取り込み先の計測元。
        interval_minutes: 区間の長さ（分）。
        readings: 計測値。ファイルに並んでいた順。
    """

    format: str
    source_kind: SourceKind
    interval_minutes: int
    readings: tuple[Reading, ...]


@dataclass(frozen=True, slots=True)
class Problem:
    """誤りの場所と理由。理由には、計測値などのファイルの中身を含めない。

    Attributes:
        line: ファイルの先頭を 1 とした行番号。ファイル全体の誤りなら None。
        reason: 利用者向けの理由。
    """

    line: int | None
    reason: str


class CsvError(Exception):
    """誤りがあるため、ファイル全体を取り込めない。

    Attributes:
        problems: 誤りの一覧。多いときは、先頭の `MAX_LISTED_PROBLEMS` 件だけ。
        total: 見つかった誤りの総数。
    """

    def __init__(self, problems: tuple[Problem, ...], total: int) -> None:
        super().__init__(f"CSV に誤りが {total} 件あります")
        self.problems = problems
        self.total = total


class Problems:
    """読み取りの途中で見つかった誤りをためる。"""

    def __init__(self) -> None:
        self._listed: list[Problem] = []
        self._total = 0

    def add(self, line: int | None, reason: str) -> None:
        """誤りを加える。"""
        self._total += 1
        if len(self._listed) < MAX_LISTED_PROBLEMS:
            self._listed.append(Problem(line, reason))

    def raise_if_any(self) -> None:
        """誤りが 1 つでもあれば、CsvError を送出する。"""
        if self._total:
            raise CsvError(tuple(self._listed), self._total)


def file_error(reason: str) -> CsvError:
    """行を特定できない、ファイル全体の誤りを返す。"""
    return CsvError((Problem(None, reason),), 1)
