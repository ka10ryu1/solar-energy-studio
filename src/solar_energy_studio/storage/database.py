"""SQLite への接続、トランザクション、スキーマの移行を扱う。

設計と理由は docs/architecture.md の「データモデル」と「DB の更新（マイグレーション）」を参照する。
"""

import logging
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from solar_energy_studio.models import JST

logger = logging.getLogger(__name__)

# 別のアプリの DB と見分けるため、DB の先頭に記録する番号（"SESD" の文字コード）
APPLICATION_ID = 0x53455344

# 要素 i は、版 i から i+1 への移行。公開した要素は書き換えず、変更は末尾に加える
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        f"PRAGMA application_id = {APPLICATION_ID}",
        """
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('actual', 'demo')),
            interval_minutes INTEGER NOT NULL CHECK (interval_minutes > 0 AND 60 % interval_minutes = 0)
        ) STRICT
        """,
        """
        CREATE TABLE imports (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources (id),
            format TEXT NOT NULL,
            file_name TEXT,
            file_sha256 TEXT,
            file_modified_at INTEGER,
            imported_at INTEGER NOT NULL,
            row_count INTEGER NOT NULL,
            added_rows INTEGER NOT NULL,
            changed_values INTEGER NOT NULL,
            kept_values INTEGER NOT NULL
        ) STRICT
        """,
        """
        CREATE TABLE readings (
            source_id INTEGER NOT NULL REFERENCES sources (id),
            start_at INTEGER NOT NULL,
            generation_wh INTEGER CHECK (generation_wh >= 0),
            consumption_wh INTEGER CHECK (consumption_wh >= 0),
            sell_wh INTEGER CHECK (sell_wh >= 0),
            buy_wh INTEGER CHECK (buy_wh >= 0),
            import_id INTEGER NOT NULL REFERENCES imports (id),
            PRIMARY KEY (source_id, start_at)
        ) STRICT, WITHOUT ROWID
        """,
        """
        CREATE TABLE reading_changes (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL,
            start_at INTEGER NOT NULL,
            item TEXT NOT NULL CHECK (item IN ('generation', 'consumption', 'sell', 'buy')),
            old_wh INTEGER,
            new_wh INTEGER NOT NULL,
            import_id INTEGER NOT NULL REFERENCES imports (id),
            FOREIGN KEY (source_id, start_at) REFERENCES readings (source_id, start_at)
        ) STRICT
        """,
        "CREATE INDEX idx_reading_changes_reading ON reading_changes (source_id, start_at)",
    ),
)


class StorageError(RuntimeError):
    """DB を安全に使えない状態。メッセージは利用者向けで、パスを含めない。

    Attributes:
        reason: ログに書く、英語の理由の名前。パスや値を含めない。元の例外をつなげた場合は、そちらで分かるため None。
    """

    def __init__(self, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


@contextmanager
def open_database(path: Path) -> Generator[sqlite3.Connection]:
    """DB を開き、ブロックを抜けるときに閉じる。DB がなければ作り、版が古ければ更新する。

    `sqlite3.Connection` の `with` では接続が閉じず、Windows ではファイルがロックされたままになるため、
    必ずこの関数で開く。接続は、開いたスレッドの中だけで使う。

    Args:
        path: DB の絶対パス。フォルダがなければ作る。

    Yields:
        最新の版の DB への接続。変更は `transaction` の中で行う。

    Raises:
        StorageError: DB が壊れている、別のアプリのもの、またはアプリより新しい場合や、開くこと・更新に失敗した場合。
            保存先がネットワーク上のフォルダ（UNC パス）の場合。
    """
    with closing(_connect(path)) as conn:
        yield conn


@contextmanager
def describing_errors() -> Generator[None]:
    """ブロック内での DB の読み書きの失敗を、利用者向けの理由を付けた StorageError に変える。"""
    try:
        yield
    except sqlite3.Error as error:
        raise StorageError(_describe_error(error)) from error


@contextmanager
def transaction(conn: sqlite3.Connection) -> Generator[None]:
    """ブロック内の変更を 1 つのトランザクションにまとめる。例外が起きたら、すべて取り消す。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        # 容量不足などでは SQLite が先に取り消しており、重ねて実行すると元の例外が隠れる
        if conn.in_transaction:
            conn.execute("ROLLBACK")

        raise


def _describe_error(error: sqlite3.Error) -> str:
    # sqlite3 モジュール自身が出す例外には、SQLite のエラー番号がない。下位 8 ビットが大まかな種類を表す
    match getattr(error, "sqlite_errorcode", 0) & 0xFF:
        case sqlite3.SQLITE_FULL:
            return "データの保存先の空き容量が足りません"
        case sqlite3.SQLITE_READONLY:
            return (
                "DB に書き込めません。DB のファイルと保存先のフォルダが、読み取り専用になっていないか確かめてください"
            )
        case _:
            return "DB を読み書きできませんでした。ほかの処理が使用中か、保存先に問題がある可能性があります"


def _connect(path: Path) -> sqlite3.Connection:
    # Windows の UNC パス（\\server\share）は、SQLite の URI では開けず、_check_application で失敗する。
    # ファイルのロックも当てにできない場所なので、理由が分かるエラーで先に断る
    if path.drive.startswith("\\\\"):
        raise StorageError(
            "ネットワーク上のフォルダには DB を置けません。保存先に、この PC の中のフォルダを指定してください",
            "network_folder",
        )

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _check_application(path)
        conn = sqlite3.connect(path, autocommit=True)
        try:
            _prepare(conn, path)
        except BaseException:
            conn.close()
            raise

    except OSError as error:
        # OSError のメッセージにはパスが入るため、元の例外をつなげない
        name = type(error).__name__
        raise StorageError(f"データの保存先を読み書きできません（{name}）", name) from None
    except sqlite3.OperationalError as error:
        raise StorageError("DB を開けません。ほかの処理が使用中か、保存先を読み書きできない可能性があります") from error
    except sqlite3.DatabaseError as error:
        raise StorageError("DB が壊れているか、SQLite のファイルではありません") from error

    return conn


def _check_application(path: Path) -> None:
    """別のアプリの DB を、書き込みができる接続で開く前に見分ける。

    通常の接続では、開いて読むだけでも、残っていたログの反映などでファイルが変わることがある。
    """
    if not path.exists():
        return

    try:
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)) as conn:
            _check_application_id(conn)

    except sqlite3.DatabaseError as error:
        # この開き方はロックを無視するため、別の接続が書き込んでいる途中のファイルは壊れて見えることがある。
        # ロックを守る通常の接続で確かめ直す
        if error.sqlite_errorcode != sqlite3.SQLITE_CORRUPT:
            raise


def _check_application_id(conn: sqlite3.Connection) -> None:
    # 作成の途中で止まると、空のファイルが残る。新しい DB として扱う
    if _read_pragma(conn, "page_count") > 0 and _read_pragma(conn, "application_id") != APPLICATION_ID:
        raise StorageError("このアプリの DB ではありません", "another_application")


def _prepare(conn: sqlite3.Connection, path: Path) -> None:
    _check_application_id(conn)
    version = _read_supported_version(conn)
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise StorageError("DB が壊れています", "integrity_check")

    if version < len(MIGRATIONS):
        _migrate(conn, path)

    conn.execute("PRAGMA foreign_keys = ON")


def _read_supported_version(conn: sqlite3.Connection) -> int:
    version = _read_pragma(conn, "user_version")
    if not 0 <= version <= len(MIGRATIONS):
        raise StorageError(
            f"DB の版（{version}）に、このアプリ（{len(MIGRATIONS)} まで）が対応していません。アプリを更新してください",
            "unsupported_version",
        )

    return version


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    # 有効のままだと、参照されているテーブルを作り直せない。トランザクションの中では切り替えられない
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with transaction(conn):
            # ロックを待つ間に、別の処理が更新を終えていることがあるため、読み直す
            version = _read_supported_version(conn)
            if version == len(MIGRATIONS):
                return

            if version > 0:
                _back_up(path, version)

            for statements in MIGRATIONS[version:]:
                for statement in statements:
                    conn.execute(statement)

            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageError(
                    "DB の更新に失敗しました（参照の不整合）。元のデータは変わっていません", "foreign_key_check"
                )

            conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
    except sqlite3.Error as error:
        raise StorageError("DB の作成か更新に失敗しました。元のデータは変わっていません") from error

    logger.info("database migrated: from=%d to=%d", version, len(MIGRATIONS))


def _back_up(path: Path, version: int) -> None:
    """更新前の写しを作る。同じ名前のファイルがあれば、上書きせずに失敗する。"""
    timestamp = datetime.now(JST).strftime("%Y%m%d-%H%M%S-%f")
    backup_path = path.with_name(f"{path.stem}.v{version}-{timestamp}{path.suffix}")
    backup_path.touch(exist_ok=False)
    try:
        # 更新中の接続からは写せない（終わらなくなる）ため、読み取り用の接続を別に開く
        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(backup_path)) as target:
            source.backup(target)
    except BaseException:
        # 途中までの写しを、使えるものと間違えないように消す
        backup_path.unlink()
        raise

    logger.info("database backed up: version=%d", version)


def _read_pragma(conn: sqlite3.Connection, name: str) -> int:
    return int(conn.execute(f"PRAGMA {name}").fetchone()[0])
