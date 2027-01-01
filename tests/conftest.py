import signal
from collections.abc import Iterator
from pathlib import Path

import nicegui
import pytest
from hypothesis import settings
from server_helpers import free_port

from solar_energy_studio import config

# Hypothesis の既定では、1 例が 200 ミリ秒を超えると失敗する。PC の負荷で結果が変わらないように、制限をなくす
settings.register_profile("no-deadline", settings(), deadline=None)
settings.load_profile("no-deadline")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # 開発者の環境変数がテストに影響しないようにする
    monkeypatch.setenv("SES_DATA_DIR", "")
    monkeypatch.setenv("SES_PORT", "")
    monkeypatch.setenv("SES_LAN", "")
    monkeypatch.setenv("SES_LAN_ADDRESS", "")


@pytest.fixture
def isolated_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """アプリの `main` を、このプロセスの中で、開発者の設定とほかのテストに影響させずに呼べるようにする。"""
    monkeypatch.setenv("SES_DATA_DIR", str(tmp_path / "data"))
    # 8080 は、開発者が使っていることがある
    monkeypatch.setenv("SES_PORT", str(free_port()))
    # 開発者の .env を読まない
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    # NiceGUI のアプリはプロセスに 1 つだけで、画面のテストの後では「起動済み」のまま残り、ミドルウェアを加えられない
    monkeypatch.setattr(nicegui.app, "middleware_stack", None)
    monkeypatch.setattr(nicegui.app, "user_middleware", [])
    # サーバーが動いていない、ほかのテストの画面で実行させない
    monkeypatch.setattr(nicegui.app, "_startup_handlers", [])
    handler = signal.getsignal(signal.SIGINT)
    yield
    # main は、止まる途中の Ctrl+C を無視するように変える
    signal.signal(signal.SIGINT, handler)
