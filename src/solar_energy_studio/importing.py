"""ファイルを調べ、取り込む前の確認に必要なものをそろえる。形式の読み取りは csv_files/、保存は storage/ が行う。"""

import hashlib
from dataclasses import dataclass
from datetime import datetime

from solar_energy_studio.csv_files.reader import ends_with_newline, read_csv
from solar_energy_studio.storage.imports import ImportData, ImportReview
from solar_energy_studio.store import EnergyStore


@dataclass(frozen=True)
class CheckedFile:
    """誤りがなく、取り込めるファイル。

    Attributes:
        data: 取り込むデータ。
        review: 取り込むと変わる内容と、注意すること。
        may_be_cut: 最後の行が改行で終わらず、途中で切れている可能性があるか。
    """

    data: ImportData
    review: ImportReview
    may_be_cut: bool


def check_file(store: EnergyStore, content: bytes, name: str, modified_at: datetime | None) -> CheckedFile:
    """ファイルを読み取り、取り込むと何が変わるかを調べる。DB は変更しない。

    Args:
        store: 取り込み先。
        content: ファイルの中身。
        name: ファイル名。フォルダのパスは含めない。
        modified_at: ファイルの更新日時。分からなければ None。

    Raises:
        CsvError: 対応していない形式の場合や、誤りのある行がある場合。
        InvalidDataError: 区間の長さが、保存済みの計測値と違う場合。
        StorageError: DB を読めない場合。
    """
    parsed = read_csv(content)
    data = ImportData(
        parsed.source_kind,
        parsed.interval_minutes,
        parsed.format,
        parsed.readings,
        file_name=name or None,
        file_sha256=hashlib.sha256(content).hexdigest(),
        file_modified_at=modified_at,
    )
    return CheckedFile(data, store.review(data), not ends_with_newline(content))
