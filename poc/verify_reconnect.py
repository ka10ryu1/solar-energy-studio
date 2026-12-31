"""通信が切れて戻ったときに、ズーム範囲と操作が保たれるかを確かめる。

スマートフォンでは、画面のロックやアプリの切り替えで通信が切れる。間に中継を挟み、指定した秒数だけ接続を断つ。
"""

import argparse
import asyncio
import contextlib
import sys
import threading

import harness
from playwright.sync_api import Browser
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

PROXY_PORT = 8610


class Proxy:
    """接続を断てる TCP の中継。"""

    def __init__(self, target_port: int) -> None:
        self._target_port = target_port
        self._writers: set[asyncio.StreamWriter] = set()
        self._loop = asyncio.new_event_loop()
        self._server: asyncio.Server | None = None
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self.restore()

    async def _pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        # 接続を断ったときに起きる例外で、想定どおりの動作
        with contextlib.suppress(ConnectionError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()

        writer.close()
        self._writers.discard(writer)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream_reader, upstream_writer = await asyncio.open_connection(harness.HOST, self._target_port)
        await asyncio.gather(self._pipe(reader, upstream_writer), self._pipe(upstream_reader, writer))

    async def _start(self) -> None:
        self._server = await asyncio.start_server(self._handle, harness.HOST, PROXY_PORT)

    async def _stop(self) -> None:
        if self._server is not None:
            self._server.close()

        for writer in list(self._writers):
            writer.transport.abort()

    def restore(self) -> None:
        """接続を受け付ける。"""
        asyncio.run_coroutine_threadsafe(self._start(), self._loop).result(timeout=5)

    def cut(self) -> None:
        """今の接続をすべて切り、新しい接続を拒む。"""
        asyncio.run_coroutine_threadsafe(self._stop(), self._loop).result(timeout=5)


def check(browser: Browser, app: str, seconds: float) -> str:
    """通信を断って戻し、画面の再読み込み、ズーム範囲、その後の操作を調べる。"""
    port = int(harness.url(app).split(":")[2].split("/")[0])
    proxy = Proxy(port)
    page = harness.open_page(
        browser,
        f"http://{harness.HOST}:{PROXY_PORT}/",
        viewport={"width": 393, "height": 659},
        is_mobile=True,
        has_touch=True,
    )
    page.evaluate("() => { window.pocMarker = true; }")
    # 期間の選択肢にない範囲にする。操作と同じ経路で Python にも通知される
    page.evaluate("() => window.poc.chart.dispatchAction({ type: 'dataZoom', start: 40, end: 60 })")
    page.wait_for_timeout(1500)
    before = harness.zoom_range(page)

    proxy.cut()
    page.wait_for_timeout(seconds * 1000)
    proxy.restore()
    page.wait_for_timeout(15_000)  # 再接続の間隔を待つ

    reloaded = not page.evaluate("() => window.pocMarker === true")
    kept = harness.zoom_range(page) == before
    count = page.evaluate("() => window.poc.count")
    page.get_by_text("週", exact=True).first.click()
    try:
        harness.wait_drawn(page, count, 10_000)
        drift = harness.drift_minutes(harness.zoom_range(page), before)
        after = f"可 範囲の維持={drift < harness.MAX_DRIFT_MINUTES}"
    except PlaywrightTimeoutError:
        after = "不可"

    page.context.close()
    proxy.cut()
    return f"切断={seconds:g}秒\t再読み込み={reloaded}\t復帰直後の範囲の維持={kept}\tその後の操作={after}"


def main() -> None:
    """指定した試作を検証する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", choices=harness.APPS)
    parser.add_argument("seconds", type=float, nargs="+", help="通信を断つ秒数")
    parser.add_argument("--reconnect-timeout", help="NiceGUI が切断後に画面の状態を保つ秒数")
    args = parser.parse_args()
    extra = ["--reconnect-timeout", args.reconnect_timeout] if args.reconnect_timeout else []
    with harness.server(args.app, *extra), harness.chromium() as browser:
        for seconds in args.seconds:
            sys.stdout.write(f"{args.app} {' '.join(extra)}\t{check(browser, args.app, seconds)}\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
