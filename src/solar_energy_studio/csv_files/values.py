"""CSV に書く値の書式。kWh と Wh の変換は、誤差が出ないよう、小数を使わずに文字のまま行う。"""

import csv
import io
import re
from collections.abc import Iterable, Sequence
from datetime import datetime

from solar_energy_studio.config import FIRST_DATE, LAST_DATE
from solar_energy_studio.models import JST, MAX_WH, Wh

# 表計算ソフトで保存し直すと「2030/1/1 9:00」や「3」の形になるため、0 で埋めない形も受け付ける。
# \d は全角の数字にも一致するため使わない
_DATETIME = re.compile(r"([0-9]{4})/([0-9]{1,2})/([0-9]{1,2}) ([0-9]{1,2}):([0-9]{2})")
_NUMBER = re.compile(r"([0-9]+)(?:\.([0-9]+))?")
_NEGATIVE = re.compile(r"-[0-9.]+")
# 1 kWh = 1000 Wh なので、Wh の整数で表せるのは小数 3 桁まで
_DECIMALS = 3
_MAX_WHOLE_DIGITS = len(str(MAX_WH)) - _DECIMALS


def format_wh(energy_wh: Wh | None) -> str:
    """電力量を kWh で返す。欠損は空欄にする。小数は 2 桁とし、値を失う場合だけ 3 桁にする。"""
    if energy_wh is None:
        return ""

    text = f"{energy_wh // 1000}.{energy_wh % 1000:03}"
    return text.removesuffix("0")


def parse_wh(text: str) -> Wh | None:
    """文字で書かれた kWh を、Wh の整数にする。空欄は欠損とする。

    Raises:
        ValueError: 0 以上の数値でない場合や、Wh の整数にできない場合。本文は利用者向けの理由で、値を含めない。
    """
    if not text:
        return None

    match = _NUMBER.fullmatch(text)
    if match is None:
        if _NEGATIVE.fullmatch(text):
            raise ValueError("負の値は取り込めません")

        raise ValueError("数値として読み取れません（使えるのは、半角の数字と小数点だけです）")

    whole, fraction = match[1].lstrip("0"), (match[2] or "").rstrip("0")
    if len(fraction) > _DECIMALS:
        raise ValueError("0.001 kWh（1 Wh）より細かい値は取り込めません")

    if len(whole) > _MAX_WHOLE_DIGITS or (energy_wh := int(whole + fraction.ljust(_DECIMALS, "0"))) > MAX_WH:
        raise ValueError("値が大きすぎます")

    return Wh(energy_wh)


def format_datetime(value: datetime) -> str:
    """日時を、日本時間で返す。"""
    return f"{value.astimezone(JST):%Y/%m/%d %H:%M}"


def parse_datetime(text: str) -> datetime:
    """日本時間の日時を読み取る。

    Raises:
        ValueError: 書式か日付が正しくない場合や、扱える範囲の外の場合。本文は利用者向けの理由で、値を含めない。
    """
    match = _DATETIME.fullmatch(text)
    if match is None:
        raise ValueError("「2030/01/01 10:00」の形で書いてください")

    year, month, day, hour, minute = map(int, match.groups())
    try:
        value = datetime(year, month, day, hour, minute, tzinfo=JST)
    except ValueError:
        raise ValueError("存在しない日時です") from None

    if not FIRST_DATE <= value.date() <= LAST_DATE:
        raise ValueError(f"{FIRST_DATE.year}年から{LAST_DATE.year}年までの日時だけを取り込めます")

    return value


def encode_csv(header: Sequence[str], rows: Iterable[Sequence[str]]) -> bytes:
    """CSV のファイルの中身を返す。

    表計算ソフトで開いたときに、文字化けしないよう BOM を付ける。先頭が = や + などのセルは数式として
    実行されうるため、渡さない。どの列もアプリが決めた文字・日時・0 以上の数値だけにし、
    ファイル名など外から受け取った文字を書かない。
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")
