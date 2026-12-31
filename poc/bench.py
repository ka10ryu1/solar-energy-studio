"""描画時間、操作時の応答、メモリ使用量を測る。

1 つの条件（試作・データ・集計単位・間引き）につきサーバーとブラウザを起動し直し、結果を 1 行の JSON で標準出力に書く。
ほかの重い処理と同時に実行しない。
"""

import argparse
import json
import re
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import harness
from chart import UNITS
from playwright.sync_api import CDPSession, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from synthetic import DATASETS

VIEWPORT = {"width": 1280, "height": 900}
WHEEL_STEPS = 10
UNRESPONSIVE_MS = 60_000
MAX_SUMMARY_DRIFT = 2  # 分。集計の表示は分未満を切り捨てる

# マウスを押す直前から、次に「描き直しが終わって 200 ミリ秒たった」までの時刻を、ブラウザの中で測る
_ARM = """
() => {
  window.poc.clicked = null;
  document.addEventListener("pointerdown", () => { window.poc.clicked = performance.now(); },
    { capture: true, once: true });
}
"""
# 画面の更新の間隔を記録する。間隔が長いほど、操作への追従が粗い
_FRAMES = """
() => {
  window.poc.frames = [];
  window.poc.recording = true;
  let previous = performance.now();
  const tick = () => {
    const now = performance.now();
    window.poc.frames.push(now - previous);
    previous = now;
    if (window.poc.recording) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
"""


def _server_memory(pid: int) -> dict[str, float]:
    """サーバーのメモリ使用量（MB）。rss は現在、peak は起動してからの最大。"""
    status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    fields = dict(line.split(":", 1) for line in status.splitlines())
    return {name: int(fields[key].split()[0]) / 1024 for name, key in (("rss", "VmRSS"), ("peak", "VmHWM"))}


def _heap(client: CDPSession) -> float:
    """ブラウザの JavaScript のメモリ使用量（MB）。不要な分を回収してから測る。"""
    client.send("HeapProfiler.collectGarbage")
    metrics = {item["name"]: item["value"] for item in client.send("Performance.getMetrics")["metrics"]}
    return metrics["JSHeapUsedSize"] / 1024 / 1024


def _load(page: Page, address: str) -> dict[str, float]:
    """ページを開き、開き始めから最初の描画の終わりまでの時間と、受信量を測る。"""
    received = [0]
    page.on(
        "websocket",
        lambda socket: socket.on("framereceived", lambda data: received.__setitem__(0, received[0] + len(data))),
    )
    page.goto(address)
    harness.wait_drawn(page, 0, UNRESPONSIVE_MS)
    # NiceGUI は最初のデータを HTML に埋め込むため、HTML と WebSocket の合計（圧縮前）で比べる
    html = page.evaluate("() => performance.getEntriesByType('navigation')[0].decodedBodySize")
    return {"load_ms": page.evaluate("() => window.poc.last"), "received_mb": (received[0] + html) / 1e6}


def _click(page: Page, label: str) -> float:
    """操作部品を押してから、描き直しが終わるまでの時間を測る。"""
    count = page.evaluate("() => window.poc.count")
    page.evaluate(_ARM)
    page.get_by_text(label, exact=True).first.click()
    harness.wait_drawn(page, count, UNRESPONSIVE_MS)
    return page.evaluate("() => window.poc.last - window.poc.clicked")


def _followed(page: Page) -> bool:
    """集計の表示範囲が、チャートの今の範囲と一致しているか。"""
    text = page.get_by_text("表示範囲:").last.inner_text()
    shown = [
        datetime.strptime(value, "%Y/%m/%d %H:%M").replace(tzinfo=UTC).timestamp() * 1000
        for value in re.findall(r"\d{4}/\d\d/\d\d \d\d:\d\d", text)
    ]
    return harness.drift_minutes((shown[0], shown[1]), harness.zoom_range(page)) < MAX_SUMMARY_DRIFT


def _zoom(page: Page) -> dict[str, float]:
    """ホイールで拡大し、画面の更新間隔と、Python 側の集計の表示が追いつくまでの時間を測る。"""
    box = page.evaluate(
        "() => { const r = window.poc.chart.getDom().getBoundingClientRect(); return [r.x, r.y, r.width]; }"
    )
    page.mouse.move(box[0] + box[2] * 0.6, box[1] + 170)
    page.wait_for_timeout(500)
    before = harness.zoom_range(page)
    page.evaluate(_FRAMES)
    started = time.perf_counter()
    for step in range(WHEEL_STEPS):
        page.mouse.wheel(0, -120 if step % 4 else 120)
        page.wait_for_timeout(50)

    # 入力がすべて処理され、画面が 1 回更新されるまで待つ
    page.evaluate("() => new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")
    finished = time.perf_counter()
    frames = page.evaluate("() => { window.poc.recording = false; return window.poc.frames; }")

    # 遅れて届くズームや集計で変わらないよう、一致が 1 秒続いたときの、一致し始めた時刻を使う
    matched: float | None = None
    while matched is None or time.perf_counter() - matched < 1:
        if time.perf_counter() - finished > UNRESPONSIVE_MS / 1000:
            raise PlaywrightTimeoutError("summary did not follow the zoom")

        if not _followed(page):
            matched = None
        elif matched is None:
            matched = time.perf_counter()

        page.wait_for_timeout(20)

    if harness.zoom_range(page) == before:
        raise PlaywrightTimeoutError("zoom did not change the range")

    return {
        "wheel_ms": (finished - started) * 1000,
        "frame_max_ms": max(frames),
        "frame_p50_ms": statistics.median(frames),
        "summary_ms": (matched - finished) * 1000,
    }


def measure(app: str, dataset: str, unit: str, reduction: str, repeat: int) -> dict[str, Any]:
    """1 つの条件を repeat 回測る。1 回ごとに新しいブラウザのコンテキストで開く。"""
    runs: list[dict[str, float]] = []
    result: dict[str, Any] = {"app": app, "dataset": dataset, "unit": unit, "reduction": reduction}
    query = {"dataset": dataset, "unit": unit, "period": "全期間", "average": "なし", "reduction": reduction}
    address = harness.url(app, **query)
    with harness.server(app) as pid, harness.chromium() as browser:
        result["server_idle_mb"] = _server_memory(pid)["rss"]
        # 最初の 1 回は、Python の読み込みと架空データの生成を含むため捨てる
        for index in range(repeat + 1):
            context = browser.new_context(viewport=VIEWPORT)
            page = context.new_page()
            page.add_init_script(harness.HOOK)
            client = context.new_cdp_session(page)
            client.send("Performance.enable")
            try:
                run = _load(page, address) | {"toggle_ms": _click(page, "消費")}
                _click(page, "消費")  # 表示に戻し、以降は 6 系列で測る
                run |= {"period_ms": _click(page, "1年"), "back_ms": _click(page, "全期間")}
                run |= _zoom(page) | {"heap_mb": _heap(client)}
            except PlaywrightTimeoutError as error:
                result["error"] = str(error).splitlines()[0]
                context.close()
                break

            context.close()
            if index:
                runs.append(run)

        result |= {f"server_{key}_mb": value for key, value in _server_memory(pid).items()}

    result["runs"] = len(runs)
    for key in runs[0] if runs else ():
        values = [run[key] for run in runs]
        result[key] = [round(value, 1) for value in (statistics.median(values), min(values), max(values))]

    return {key: round(value, 1) if isinstance(value, float) else value for key, value in result.items()}


def main() -> None:
    """引数で指定した条件を順に測る。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", nargs="+", choices=harness.APPS, default=harness.APPS)
    parser.add_argument("--dataset", nargs="+", choices=DATASETS, default=list(DATASETS))
    parser.add_argument("--unit", choices=UNITS, default="元データ")
    parser.add_argument("--reduction", default="none", help="none / lttb / large")
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    for dataset in args.dataset:
        for app in args.app:
            result = measure(app, dataset, args.unit, args.reduction, args.repeat)
            sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
