import pytest


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # 開発者の環境変数がテストに影響しないようにする
    monkeypatch.setenv("SES_DATA_DIR", "")
