"""CSV を選び、内容を確かめてから取り込む画面。"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from nicegui import ui
from nicegui.events import GenericEventArguments, UploadEventArguments

from solar_energy_studio.config import FIRST_DATE, MAX_IMPORT_BYTES, MAX_IMPORT_MEGABYTES
from solar_energy_studio.csv_files.content import CsvError
from solar_energy_studio.gui.import_text import (
    describe_cautions,
    describe_file,
    describe_problem,
    describe_problem_count,
    describe_result,
)
from solar_energy_studio.importing import CheckedFile, check_file
from solar_energy_studio.loading import describe_failure, name_cause
from solar_energy_studio.models import JST, InvalidDataError, SourceKind
from solar_energy_studio.storage.database import StorageError
from solar_energy_studio.storage.imports import ImportPlan, ReviewChangedError
from solar_energy_studio.store import EnergyStore, ReloadError

logger = logging.getLogger(__name__)

# 標準のアップロード部品は、更新日時を Python に渡さない。選んだ直後に、ファイルを送るより先に受け取る
_SEND_MODIFIED_TIME = "(files) => emit(files[0].lastModified, Date.now())"
# ブラウザは、更新日時が分からないファイルでは、選んだときの日時を返すことになっている（W3C File API）。
# 選ぶ直前に更新されたように見えるものは、不明とする
_JUST_NOW = timedelta(seconds=5)
_MILLISECOND = timedelta(milliseconds=1)
_UNIX_EPOCH = datetime(1970, 1, 1, 9, tzinfo=JST)

# 理由を利用者向けの文で持つ例外
_EXPECTED_ERRORS = (CsvError, InvalidDataError, StorageError)


class ImportDialog:
    """取り込みの画面。ファイルの選択、確認、結果を、同じ場所に順に表示する。"""

    def __init__(self, store: EnergyStore, on_saved: Callable[[SourceKind], None]) -> None:
        """閉じた状態で作る。

        Args:
            store: 取り込み先。
            on_saved: 保存した後に、取り込み先の計測元を渡して呼ばれる関数。
        """
        self._store = store
        self._on_saved = on_saved
        self._client = ui.context.client
        # 操作を受け付けている部品と内容。ボタンを続けて押したときなどに、同じ処理を 2 度始めないために使う
        self._upload: ui.upload | None = None
        self._checked: CheckedFile | None = None
        self._modified_at: datetime | None = None
        # 外側を触れて閉じると、取り込みの途中かどうかが分からなくなる
        with ui.dialog().props("persistent") as self._dialog, ui.card().classes("w-full gap-3 ses-dialog"):
            ui.label("CSV の取り込み").classes("text-lg font-bold")
            self._body = ui.column().classes("w-full gap-3")

    def open(self) -> None:
        """ファイルの選択から始める。"""
        self._show_picker()
        self._dialog.open()

    def _close(self) -> None:
        self._dialog.close()
        self._clear()

    def _clear(self) -> None:
        self._body.clear()
        self._upload = self._checked = self._modified_at = None

    # 処理

    def _start_upload(self, event: GenericEventArguments) -> None:
        if self._upload is not None:
            self._modified_at = parse_modified_time(event.args, datetime.now(JST))
            self._upload.run_method("upload")

    async def _receive(self, event: UploadEventArguments) -> None:
        if self._upload is None or event.sender is not self._upload:
            return

        modified_at = self._modified_at
        self._show_progress("内容を確認しています…")
        file = event.file
        if file.size() > MAX_IMPORT_BYTES:
            logger.info("import rejected: action=check error=file_too_large")
            self._show_problems([f"ファイルが大きすぎます。取り込めるのは {MAX_IMPORT_MEGABYTES} MB までです"])
            return

        try:
            content = await file.read()
            checked = await asyncio.to_thread(check_file, self._store, content, file.name, modified_at)
        except _EXPECTED_ERRORS as error:
            _log_failure("check", error)
            self._show_failure(error)
            return
        except Exception as error:
            self._show_failure(error)
            raise

        if not self._client.is_deleted:
            self._show_confirmation(checked)

    async def _save(self, checked: CheckedFile) -> None:
        if self._checked is not checked:
            return

        self._show_progress("保存しています…")
        try:
            plan = await asyncio.to_thread(self._store.save, checked.data, checked.review)
        except ReviewChangedError as error:
            if not self._client.is_deleted:
                self._show_confirmation(replace(checked, review=error.review), is_changed=True)

            return
        except ReloadError as error:
            _log_failure("reload", error)
            if not self._client.is_deleted:
                self._show_problems([str(error)], headline="取り込みは保存しましたが、画面に反映できませんでした。")

            return
        except _EXPECTED_ERRORS as error:
            _log_failure("save", error)
            self._show_failure(error)
            return
        except Exception as error:
            self._show_failure(error)
            raise

        # 画面を閉じていても、ほかの画面には知らせる
        self._on_saved(checked.data.source_kind)
        if not self._client.is_deleted:
            self._show_result(checked, plan)

    # 表示

    def _show_picker(self) -> None:
        self._clear()
        with self._body:
            ui.label(
                "メーカーのアプリで書き出した CSV か、このアプリで書き出した「計測値」の CSV を選んでください。"
            ).classes("text-sm")
            self._upload = (
                ui.upload(
                    label="CSV ファイル",
                    max_file_size=MAX_IMPORT_BYTES,
                    on_upload=self._receive,
                    on_rejected=lambda: ui.notify(
                        f"選べるのは、拡張子が .csv で、{MAX_IMPORT_MEGABYTES} MB までのファイルです", type="warning"
                    ),
                )
                .props("accept=.csv flat bordered hide-upload-btn color=grey-8")
                .classes("w-full")
                .on("added", self._start_upload, js_handler=_SEND_MODIFIED_TIME)
                .on("failed", self._show_upload_failure, args=[])
            )
            ui.label(f"＋ を押して選ぶか、ここにファイルを置きます（{MAX_IMPORT_MEGABYTES} MB まで）").classes(
                "text-xs ses-muted"
            )
            self._build_buttons()

    def _show_progress(self, message: str) -> None:
        self._clear()
        with self._body, ui.row().classes("items-center"):
            ui.spinner(size="md")
            ui.label(message)

    def _show_upload_failure(self) -> None:
        logger.warning("upload failed")
        self._show_problems(["ファイルを受け取れませんでした。もう一度選んでください"])

    def _show_failure(self, error: Exception) -> None:
        if self._client.is_deleted:
            return

        if isinstance(error, CsvError):
            self._show_problems([describe_problem(p) for p in error.problems], describe_problem_count(error))
        else:
            self._show_problems([str(error) if isinstance(error, InvalidDataError) else describe_failure(error)])

    def _show_problems(
        self,
        problems: list[str],
        summary: str | None = None,
        headline: str = "取り込めませんでした。保存済みのデータは変わっていません。",
    ) -> None:
        self._clear()
        with self._body:
            ui.label(headline).classes("font-bold").props("role=alert")
            if summary is not None:
                ui.label(summary).mark("problem-count")

            with ui.column().classes("w-full gap-1 ses-problems"):
                for problem in problems:
                    ui.label(problem).classes("text-sm").mark("problem")

            self._build_buttons(("別のファイルを選ぶ", self._show_picker))

    def _show_confirmation(self, checked: CheckedFile, *, is_changed: bool = False) -> None:
        self._clear()
        self._checked = checked
        with self._body:
            if is_changed:
                ui.label(
                    "確認している間に、保存済みのデータが変わりました。まだ取り込んでいません。もう一度確かめてください。"
                ).classes("font-bold").props("role=alert")

            _build_facts(describe_file(checked))
            for caution in describe_cautions(checked):
                with ui.row().classes("w-full items-start gap-2 no-wrap ses-caution").props("role=alert"):
                    ui.icon("warning", size="sm")
                    ui.label(caution).classes("text-sm").mark("caution")

            self._build_buttons(("取り込む", lambda: self._save(checked)), close_label="中止")

    def _show_result(self, checked: CheckedFile, plan: ImportPlan) -> None:
        self._clear()
        with self._body:
            ui.label("取り込みました。").classes("font-bold").props("role=status")
            _build_facts(describe_result(plan))
            if checked.data.source_kind not in self._store.sources:
                ui.label("すべての値が空欄のため、グラフに表示できるデータはありません。").classes("text-sm")

            self._build_buttons()

    def _build_buttons(self, *actions: tuple[str, Callable[[], object]], close_label: str = "閉じる") -> None:
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(close_label, color=None, on_click=self._close).props("outline").classes("ses-button")
            for label, action in actions:
                ui.button(label, color="grey-9", on_click=action).classes("ses-button")


def parse_modified_time(args: object, now: datetime) -> datetime | None:
    """ブラウザが返した更新日時を確かめる。正しくなければ、不明（None）とする。

    計測値として受け付ける日付の範囲より前の日時も、更新日時が失われたファイルとみなして不明とする。

    Args:
        args: ファイルの更新日時と、ブラウザの今の日時。どちらも、1970 年からのミリ秒。
        now: サーバーの今の日時。
    """
    match args:
        case [int(modified_ms), int(browser_ms)] if browser_ms - modified_ms >= _JUST_NOW / _MILLISECOND:
            # 大きすぎる数は日時にできないため、先に数のまま比べる
            if not 0 <= modified_ms <= (now - _UNIX_EPOCH) / _MILLISECOND:
                return None

            # 保存する単位に合わせて、秒より下を切り捨てる
            modified_at = _UNIX_EPOCH + timedelta(seconds=modified_ms // 1000)
            return modified_at if modified_at.date() >= FIRST_DATE else None
        case _:
            return None


def _log_failure(action: str, error: Exception) -> None:
    """失敗を記録する。ファイルの内容による誤りは、利用者が直すものなので、アプリの失敗と区別する。"""
    if isinstance(error, CsvError):
        logger.info("import rejected: action=%s problems=%d", action, error.total)
    elif isinstance(error, InvalidDataError):
        logger.info("import rejected: action=%s error=%s", action, name_cause(error))
    else:
        logger.error("import failed: action=%s error=%s", action, name_cause(error))


def _build_facts(facts: list[tuple[str, str]]) -> None:
    with ui.element("dl").classes("w-full ses-facts"):
        for name, value in facts:
            with ui.element("dt").classes("text-sm ses-muted"):
                ui.label(name)

            with ui.element("dd"):
                ui.label(value).mark(name)
