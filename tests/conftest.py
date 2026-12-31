import pytest
from hypothesis import settings

# Hypothesis の既定では、1 例が 200 ミリ秒を超えると失敗する。PC の負荷で結果が変わらないように、制限をなくす
settings.register_profile("no-deadline", settings(), deadline=None)
settings.load_profile("no-deadline")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # 開発者の環境変数がテストに影響しないようにする
    monkeypatch.setenv("SES_DATA_DIR", "")
