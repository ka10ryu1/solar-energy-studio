"""DB の作成・接続・移行のテスト。"""

import errno
import logging
import os
import sqlite3
import threading
import time
import traceback
from contextlib import closing
from datetime import datetime, tzinfo
from pathlib import Path, PureWindowsPath
from typing import Any, Self

import pytest
from storage_helpers import import_data, jst

from solar_energy_studio.storage import database
from solar_energy_studio.storage.database import StorageError, open_database, transaction
from solar_energy_studio.storage.imports import save_import

DATABASE_NAME = "solar-energy.sqlite3"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / DATABASE_NAME


@pytest.fixture
def stored_path(path: Path) -> Path:
    """計測値と修正の履歴がある DB。"""
    with open_database(path) as conn:
        save_import(conn, import_data(("2030/01/01 10:00", 3000, 500, None, 0), ("2030/01/01 11:00", 3200, 600, 0, 0)))
        save_import(conn, import_data(("2030/01/01 11:00", 3100, 600, 0, 0)))

    return path


def add_migration(monkeypatch: pytest.MonkeyPatch, *statements: str) -> int:
    """架空の移行を末尾に加え、移行前の版を返す。"""
    version = len(database.MIGRATIONS)
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, statements))
    return version


def files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def contents(path: Path) -> tuple[int, list[str]]:
    """DB の版と、スキーマとデータの全体を返す。"""
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0], list(conn.iterdump())


def backups(path: Path) -> list[Path]:
    return sorted(other for other in path.parent.iterdir() if other != path)


def assert_path_is_hidden(error: BaseException, folder: Path) -> None:
    """ログに記録される、元の例外を含めた全体に、パスがないことを確かめる。"""
    text = "".join(traceback.format_exception(error))
    # OSError のメッセージでは、Windows の区切り文字が 2 つ重ねて表示される
    assert str(folder) not in text.replace("\\\\", "\\")


def open_in_background(path: Path) -> tuple[threading.Thread, list[StorageError]]:
    """別のスレッドで DB を開き、ロックを待つ状態になるまで待つ。"""
    errors: list[StorageError] = []

    def run() -> None:
        try:
            with open_database(path):
                pass

        except StorageError as error:
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(0.3)
    return thread, errors


def test_database_is_created_with_missing_folders(tmp_path: Path) -> None:
    # URI で特別な意味を持つ文字を含める（Windows で使えない ? は除く）
    path = tmp_path / "電力 データ #1 %41" / "app" / DATABASE_NAME

    with open_database(path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}

    assert tables == {"sources", "imports", "readings", "reading_changes"}
    # 既にある DB は、最初に URI で開いて確かめる
    with open_database(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM readings").fetchone() == (0,)

    # 更新する前のデータがないため、写しは作らない
    assert backups(path) == []
    # URI の解釈を誤ると、別の名前のファイルができる
    assert list(tmp_path.iterdir()) == [path.parent.parent]


def test_empty_file_is_treated_as_new_database(path: Path) -> None:
    path.touch()

    with open_database(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM readings").fetchone() == (0,)


def test_reopening_does_not_change_files(stored_path: Path) -> None:
    before = files(stored_path.parent)

    with open_database(stored_path):
        pass

    assert files(stored_path.parent) == before


def test_connection_is_closed_after_block(path: Path) -> None:
    with open_database(path) as conn:
        pass

    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def test_foreign_keys_are_enforced(path: Path) -> None:
    with open_database(path) as conn, pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("INSERT INTO readings (source_id, start_at, import_id) VALUES (1, 0, 1)")


@pytest.mark.parametrize("version", [-1, 999])
def test_unsupported_version_is_rejected_without_writing(stored_path: Path, version: int) -> None:
    with closing(sqlite3.connect(stored_path)) as conn:
        conn.execute(f"PRAGMA user_version = {version}")

    before = files(stored_path.parent)

    with pytest.raises(StorageError, match="対応していません") as error, open_database(stored_path):
        pass

    assert error.value.reason == "unsupported_version"

    assert files(stored_path.parent) == before


@pytest.mark.parametrize("version", [0, 1])
def test_database_of_another_application_is_rejected_without_writing(path: Path, version: int) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.execute(f"PRAGMA user_version = {version}")

    before = files(path.parent)

    with pytest.raises(StorageError, match="このアプリの DB ではありません") as error, open_database(path):
        pass

    assert error.value.reason == "another_application"
    assert files(path.parent) == before


def test_unfinished_changes_of_another_application_are_not_touched(tmp_path: Path, path: Path) -> None:
    # 書き込み先行ログ（WAL）が残った DB は、通常の接続で開いて閉じると、ログが本体に反映されて消える
    original = tmp_path / "original.db"
    with closing(sqlite3.connect(original)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE notes (body TEXT)")
        path.write_bytes(original.read_bytes())
        path.with_name(f"{path.name}-wal").write_bytes(original.with_name("original.db-wal").read_bytes())

    before = files(tmp_path)

    with pytest.raises(StorageError, match="このアプリの DB ではありません"), open_database(path):
        pass

    assert files(tmp_path) == before


def test_broken_file_is_rejected_without_writing(stored_path: Path) -> None:
    with closing(sqlite3.connect(stored_path)) as conn:
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        [index_page] = conn.execute(
            "SELECT rootpage FROM sqlite_schema WHERE name = 'idx_reading_changes_reading'"
        ).fetchone()

    valid = stored_path.read_bytes()
    # インデックスの唯一の項目がページの末尾にあり、最後の 4 バイトが区間の始まりを表す
    index_end = page_size * index_page
    start_at = int(jst("2030/01/01 11:00").timestamp())
    assert valid[index_end - 4 : index_end] == start_at.to_bytes(4)
    broken_files = {
        "short text": b"hello",
        "long text": b"hello," * 2000,
        "truncated": valid[: page_size * 3],
        "broken page": valid[:page_size] + b"\xff" * page_size + valid[page_size * 2 :],
        # 読み出しではエラーにならず、テーブルとの食い違いを調べて初めて分かる
        "index mismatch": valid[: index_end - 4] + (start_at + 1).to_bytes(4) + valid[index_end:],
    }
    assert len(valid) > page_size * 3

    for name, content in broken_files.items():
        stored_path.write_bytes(content)

        with pytest.raises(StorageError, match="壊れて") as error, open_database(stored_path):
            pytest.fail(f"opened: {name}")

        # ほかは SQLite の例外がつながっていて、理由が分かる
        assert error.value.reason == ("integrity_check" if name == "index mismatch" else None)
        assert files(stored_path.parent) == {DATABASE_NAME: content}, name


def test_unusable_location_is_reported_without_path(tmp_path: Path) -> None:
    (tmp_path / "file").touch()
    (tmp_path / "folder").mkdir()

    for path in (tmp_path / "file" / DATABASE_NAME, tmp_path / "folder"):
        with pytest.raises(StorageError) as error, open_database(path):
            pass

        assert_path_is_hidden(error.value, tmp_path)


def test_network_folder_is_rejected() -> None:
    # Windows 以外でも確かめられるよう、Windows のパスとして解釈する型を渡す
    path: Any = PureWindowsPath(r"\\server\share\app") / DATABASE_NAME

    with pytest.raises(StorageError, match="ネットワーク上のフォルダ") as error, open_database(path):
        pass

    assert error.value.reason == "network_folder"
    assert "server" not in str(error.value)


def test_changes_are_rolled_back_when_transaction_fails(path: Path) -> None:
    with open_database(path) as conn:
        with pytest.raises(sqlite3.IntegrityError), transaction(conn):
            # 1 行目は正しく、2 行目で失敗する
            conn.executemany(
                "INSERT INTO sources (name, kind, interval_minutes) VALUES (?, 'demo', ?)", [("a", 60), ("b", 45)]
            )

        assert not conn.in_transaction
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone() == (0,)


def test_original_error_is_kept_when_sqlite_already_rolled_back(path: Path) -> None:
    with (
        open_database(path) as conn,
        pytest.raises(sqlite3.IntegrityError, match="interval_minutes"),
        transaction(conn),
    ):
        # 容量不足などで、SQLite が自動で取り消す状況を再現する
        conn.execute("INSERT OR ROLLBACK INTO sources (name, kind, interval_minutes) VALUES ('a', 'demo', 45)")


def test_migration_keeps_data_and_copies_database_before_update(
    stored_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    before = contents(stored_path)
    caplog.set_level(logging.INFO)
    version = add_migration(monkeypatch, "ALTER TABLE imports ADD COLUMN note TEXT")

    with open_database(stored_path) as conn:
        assert conn.execute("SELECT note FROM imports").fetchall() == [(None,), (None,)]
        assert conn.execute("SELECT generation_wh FROM readings ORDER BY start_at").fetchall() == [(3000,), (3100,)]
        assert conn.execute("PRAGMA user_version").fetchone() == (version + 1,)

    [backup] = backups(stored_path)
    assert backup.name.startswith(f"solar-energy.v{version}-")
    # Git の管理対象から外れる拡張子
    assert backup.suffix == ".sqlite3"
    assert contents(backup) == before
    assert str(stored_path.parent) not in caplog.text

    # 更新が済んでいれば、次に開いても写しを増やさない
    with open_database(stored_path):
        pass

    assert backups(stored_path) == [backup]


def test_failed_migration_keeps_original_database(stored_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = contents(stored_path)
    monkeypatch.setattr(database, "MIGRATIONS", database.MIGRATIONS)
    with monkeypatch.context() as patch:
        add_migration(
            patch,
            "ALTER TABLE imports ADD COLUMN note TEXT",
            "UPDATE readings SET generation_wh = 0",
            "DROP TABLE reading_changes",
            "UPDATE missing_table SET a = 1",
        )
        for _ in range(2):
            with pytest.raises(StorageError, match="元のデータは変わっていません"), open_database(stored_path):
                pass

            assert contents(stored_path) == before

    # 以前の写しを上書きせず、それぞれが元の内容を保つ
    assert [contents(backup) for backup in backups(stored_path)] == [before, before]

    # 直した移行なら、そのまま続けられる
    add_migration(monkeypatch, "ALTER TABLE imports ADD COLUMN note TEXT")
    with open_database(stored_path) as conn:
        assert conn.execute("SELECT note FROM imports").fetchall() == [(None,), (None,)]


def test_existing_copy_is_not_overwritten(stored_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            return cls(2030, 1, 1, 10, tzinfo=tz)

    monkeypatch.setattr(database, "datetime", FixedDatetime)
    add_migration(monkeypatch, "UPDATE missing_table SET a = 1")
    with pytest.raises(StorageError), open_database(stored_path):
        pass

    [backup] = backups(stored_path)
    backup.write_bytes(b"previous copy")
    before = contents(stored_path)

    with pytest.raises(StorageError, match="FileExistsError"), open_database(stored_path):
        pass

    assert backup.read_bytes() == b"previous copy"
    assert backups(stored_path) == [backup]
    assert contents(stored_path) == before


def test_migration_breaking_references_is_rejected(stored_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = contents(stored_path)
    add_migration(monkeypatch, "DELETE FROM readings")

    with pytest.raises(StorageError, match="参照の不整合") as error, open_database(stored_path):
        pass

    assert error.value.reason == "foreign_key_check"

    assert contents(stored_path) == before


def test_migration_can_rebuild_readings_with_history(stored_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with closing(sqlite3.connect(stored_path)) as conn:
        [create_readings] = conn.execute("SELECT sql FROM sqlite_schema WHERE name = 'readings'").fetchone()

    add_migration(
        monkeypatch,
        create_readings.replace("CREATE TABLE readings", "CREATE TABLE readings_new"),
        "INSERT INTO readings_new SELECT * FROM readings",
        "DROP TABLE readings",
        "ALTER TABLE readings_new RENAME TO readings",
    )

    with open_database(stored_path) as conn:
        assert conn.execute("SELECT generation_wh FROM readings ORDER BY start_at").fetchall() == [(3000,), (3100,)]
        assert conn.execute("SELECT old_wh, new_wh FROM reading_changes").fetchall() == [(3200, 3100)]
        # 作り直した後の接続でも、外部キーの検査が有効に戻っている
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute("DELETE FROM readings")


def test_database_is_not_updated_when_copy_cannot_be_created(
    stored_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = contents(stored_path)
    add_migration(monkeypatch, "ALTER TABLE imports ADD COLUMN note TEXT")

    def fail(self: Path, **_: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", str(self))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "touch", fail)
        with pytest.raises(StorageError) as error, open_database(stored_path):
            pass

    assert_path_is_hidden(error.value, stored_path.parent)
    assert contents(stored_path) == before
    assert backups(stored_path) == []


def test_incomplete_copy_is_removed(stored_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = contents(stored_path)
    add_migration(monkeypatch, "ALTER TABLE imports ADD COLUMN note TEXT")
    connect = sqlite3.connect

    def connect_except_copy(target: Any, **kwargs: Any) -> Any:
        if isinstance(target, Path) and target != stored_path:
            raise sqlite3.OperationalError("database or disk is full")

        return connect(target, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", connect_except_copy)
        with pytest.raises(StorageError, match="元のデータは変わっていません"), open_database(stored_path):
            pass

    assert contents(stored_path) == before
    assert backups(stored_path) == []


def test_migration_finished_by_another_process_is_not_repeated(
    stored_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    statement = "ALTER TABLE imports ADD COLUMN note TEXT"
    version = add_migration(monkeypatch, statement)

    with closing(sqlite3.connect(stored_path, autocommit=True)) as other, transaction(other):
        thread, errors = open_in_background(stored_path)
        other.execute(statement)
        other.execute(f"PRAGMA user_version = {version + 1}")

    thread.join()

    assert errors == []
    assert backups(stored_path) == []


def open_while_being_written(path: Path) -> list[StorageError]:
    """別の接続が書き込んでいる途中で開き、書き込みが終わった後の結果を返す。"""
    valid = path.read_bytes()
    with closing(sqlite3.connect(path, autocommit=True)) as other:
        # 先頭に記録されたページ数より、ファイルがまだ短い状態を再現する
        other.execute("BEGIN EXCLUSIVE")
        os.truncate(path, len(valid) // 2)
        thread, errors = open_in_background(path)
        path.write_bytes(valid)
        other.execute("COMMIT")

    thread.join()
    assert path.read_bytes() == valid
    return errors


def test_file_being_written_is_not_reported_as_broken(stored_path: Path) -> None:
    assert open_while_being_written(stored_path) == []


def test_database_of_another_application_being_written_is_rejected(path: Path) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE notes (body TEXT)")

    [error] = open_while_being_written(path)

    assert str(error) == "このアプリの DB ではありません"
