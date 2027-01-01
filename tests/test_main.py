"""起動の処理のテスト。準備の失敗で止まることだけは、実際にサーバーを起動して確かめる。"""

import os
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import Future
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from server_helpers import server_environment
from starlette.formparsers import MultiPartParser

from solar_energy_studio import __main__ as app
from solar_energy_studio import config
from solar_energy_studio.models import JST
from solar_energy_studio.storage.database import open_database
from solar_energy_studio.store import EnergyStore

# 第 2 引数が early なら、準備が終わってからサーバーを起動する。
# late なら、サーバーが動き出すまで架空データの作成を待たせる
RUN_APP = """
import sys, time
from pathlib import Path
from nicegui.server import Server
from solar_energy_studio import __main__ as app, config, loading

generate = loading.generate_readings
start = app.start_loading

def start_and_wait(*args):
    loaded = start(*args)
    loaded.exception()
    return loaded

def generate_late(last_day):
    while not getattr(getattr(Server, "instance", None), "started", False):
        time.sleep(0.01)

    return generate(last_day)

config.PROJECT_ROOT = Path(sys.argv[1])
if sys.argv[2] == "late":
    loading.generate_readings = generate_late
else:
    app.start_loading = start_and_wait

sys.exit(app.main())
"""


pytestmark = pytest.mark.usefixtures("isolated_main")


@pytest.fixture
def run_options(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    options: dict[str, Any] = {}
    monkeypatch.setattr("nicegui.ui.run", lambda root, **kwargs: options.update(kwargs))
    return options


def raising(error: BaseException) -> Callable[..., None]:
    def run(*_: Any, **__: Any) -> None:
        raise error

    return run


def test_server_listens_only_on_this_computer(run_options: dict[str, Any]) -> None:
    assert app.main() == 0

    assert run_options["host"] == "127.0.0.1"
    assert run_options["port"] == int(os.environ["SES_PORT"])
    assert run_options["reconnect_timeout"] == 600
    # 止めるときに、残った要求を待ち続けない
    assert run_options["timeout_graceful_shutdown"] == 3
    assert run_options["reload"] is False
    # インターネットを経由した公開（on_air）を使わない
    assert "on_air" not in run_options


def test_uploaded_files_stay_in_memory(monkeypatch: pytest.MonkeyPatch, run_options: dict[str, Any]) -> None:
    """既定では、1 MB を超えるファイルの写しが OS の一時フォルダに作られる。取り込める大きさまでは作らせない。"""
    monkeypatch.setattr(MultiPartParser, "spool_max_size", 1024 * 1024)

    assert app.main() == 0

    assert run_options
    assert MultiPartParser.spool_max_size == config.MAX_IMPORT_BYTES


def test_demo_data_ends_yesterday(monkeypatch: pytest.MonkeyPatch, run_options: dict[str, Any]) -> None:
    days: list[Any] = []

    def record(_: Path, last_day: date) -> Future[EnergyStore]:
        days.append(last_day)
        loaded: Future[EnergyStore] = Future()
        loaded.set_result(EnergyStore(Path(), {}))
        return loaded

    monkeypatch.setattr("solar_energy_studio.__main__.start_loading", record)
    before = datetime.now(JST).date()

    app.main()

    # 実行中に日付が変わった場合も認める
    assert days[0] in {before - timedelta(days=1), datetime.now(JST).date() - timedelta(days=1)}


def test_database_error_stops_startup_with_reason(
    tmp_path: Path, run_options: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "solar-energy.sqlite3").write_text("SQLite のファイルではない", encoding="utf-8")

    assert app.main() == 1

    message = capsys.readouterr().err
    assert "起動できませんでした。DB が壊れているか、SQLite のファイルではありません" in message
    assert str(tmp_path) not in message
    assert not run_options


@pytest.mark.parametrize("timing", ["early", "late"])
def test_failure_after_opening_database_stops_server_with_reason(tmp_path: Path, timing: str) -> None:
    """だれも画面を開いていなくても、サーバーの起動の前後どちらで失敗しても、理由を示して止まる。"""
    with open_database(tmp_path / "data" / "solar-energy.sqlite3") as conn:
        conn.execute("CREATE TRIGGER stop BEFORE INSERT ON readings BEGIN SELECT RAISE(ABORT, 'secret'); END")

    result = subprocess.run(  # noqa: S603  このファイルで決めたコマンドだけを実行する
        [sys.executable, "-c", RUN_APP, str(tmp_path), timing],
        env=server_environment(),
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )

    assert result.returncode == 1
    assert "起動できませんでした。DB を読み書きできませんでした" in result.stderr
    for detail in ("Traceback", "secret", str(tmp_path)):
        assert detail not in result.stdout + result.stderr


def test_unusable_port_stops_startup_with_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("nicegui.ui.run", raising(SystemExit(1)))

    assert app.main() == 1
    assert f"起動できませんでした。ポート {os.environ['SES_PORT']}" in capsys.readouterr().err


def test_interrupt_is_normal_exit(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("nicegui.ui.run", raising(KeyboardInterrupt()))

    assert app.main() == 0
    assert "Traceback" not in capsys.readouterr().err


def test_invalid_port_stops_startup_with_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_options: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SES_PORT", "secret")

    assert app.main() == 1

    message = capsys.readouterr().err
    assert "起動できませんでした。SES_PORT には、1024 から 65535 までの整数" in message
    assert "secret" not in message
    assert not run_options
    assert not (tmp_path / "data").exists()
