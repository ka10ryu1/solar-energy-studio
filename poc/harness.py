"""検証スクリプトで共通の、試作サーバーとブラウザの起動・操作。"""

import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Page, sync_playwright

POC_DIR = Path(__file__).parent
HOST = "127.0.0.1"
# 表示範囲が「保たれた」とみなす、ずれの上限
MAX_DRIFT_MINUTES = 1
APPS = ("streamlit-echarts", "streamlit-v2", "nicegui")
_PORTS = {"streamlit-echarts": 8601, "streamlit-v2": 8602, "nicegui": 8603}
_SCRIPTS = {"streamlit-echarts": "app_streamlit_echarts.py", "streamlit-v2": "app_streamlit_v2.py"}

# ページの読み込み前に入れる。描画が終わるたびに呼ばれ、チャートの実体と時刻を残す
HOOK = """
window.poc = { chart: null, count: 0, last: 0 };
window.pocFinished = (chart) => {
  window.poc.chart = chart;
  window.poc.count += 1;
  window.poc.last = performance.now();
};
"""


def url(app: str, **params: str) -> str:
    """試作の URL を返す。画面の初期状態はクエリで指定する。"""
    return f"http://{HOST}:{_PORTS[app]}/?{urllib.parse.urlencode(params)}"


@contextmanager
def server(app: str, *extra: str) -> Iterator[int]:
    """試作のサーバーを起動し、プロセス ID を返す。終わるときに必ず停止する。"""
    port = str(_PORTS[app])
    if app == "nicegui":
        command = [sys.executable, "app_nicegui.py", "--port", port, *extra]
    else:
        command = [sys.executable, "-m", "streamlit", "run", _SCRIPTS[app], "--server.port", port, *extra]

    env = os.environ | {"PYTHONUNBUFFERED": "1"}
    process = subprocess.Popen(command, cwd=POC_DIR, env=env, stdout=subprocess.DEVNULL)  # noqa: S603 固定の引数だけを渡す
    try:
        _wait_ready(process, f"http://{HOST}:{port}/")
        yield process.pid
    finally:
        process.terminate()
        process.wait(timeout=20)


def _wait_ready(process: subprocess.Popen[bytes], address: str) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"server exited: code={process.returncode}")

        try:
            with urllib.request.urlopen(address, timeout=2):  # noqa: S310 自分で起動した http のサーバーだけ
                return
        except urllib.error.URLError, ConnectionError, TimeoutError:
            time.sleep(0.2)

    raise TimeoutError(f"server not ready: address={address}")


@contextmanager
def chromium() -> Iterator[Browser]:
    """Chromium（ヘッドレス）を起動する。"""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            yield browser
        finally:
            browser.close()


def open_page(browser: Browser, address: str, **context: Any) -> Page:
    """ページを開き、チャートの最初の描画が終わるまで待つ。"""
    page = browser.new_context(**context).new_page()
    page.add_init_script(HOOK)
    page.goto(address)
    wait_drawn(page, 0)
    return page


def wait_drawn(page: Page, count: int, timeout: float = 60_000) -> None:
    """描画が count 回より多く終わり、200 ミリ秒のあいだ次の描画がなくなるまで待つ。"""
    page.wait_for_function(
        "(n) => window.poc.count > n && performance.now() - window.poc.last > 200", arg=count, timeout=timeout
    )


def zoom_range(page: Page) -> tuple[int, int]:
    """チャートが表示している時刻の範囲（ミリ秒）を返す。"""
    start, end = page.evaluate(
        "() => { const z = window.poc.chart.getOption().dataZoom[0]; return [z.startValue, z.endValue]; }"
    )
    return round(start), round(end)


def drift_minutes(actual: tuple[float, float], expected: tuple[float, float]) -> float:
    """2 つの表示範囲の、両端のずれの大きいほう（分）を返す。"""
    return max(abs(a - b) for a, b in zip(actual, expected, strict=True)) / 60_000
