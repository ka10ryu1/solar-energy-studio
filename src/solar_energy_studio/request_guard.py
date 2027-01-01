"""別の Web サイトからの接続を、アプリの入口で断る。"""

import logging
import math
import time
from collections.abc import Collection

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketClose

# 断られたサイトは接続を繰り返しうるため、ログがあふれないよう、同じ理由はこの間隔に 1 度だけ残す
LOG_INTERVAL_SECONDS = 60.0

logger = logging.getLogger(__name__)


class RequestGuard:
    """Host と Origin が許可したものでなければ 403 で断る ASGI ミドルウェア。HTTP と WebSocket の両方を調べる。

    通した HTTP の応答には、ほかのサイトの画面への埋め込みを禁止するヘッダーを付ける。想定外のエラーの応答（500）は、
    この外側で作られるため付かない。
    """

    def __init__(self, app: ASGIApp, allowed_hosts: Collection[str]) -> None:
        """検査の対象と、許可するアドレスを決める。

        Args:
            app: 検査を通った要求を渡す先。
            allowed_hosts: 許可する Host。ブラウザが送る形（小文字の `名前:ポート`）で書く。
        """
        self._app = app
        self._allowed_hosts = frozenset(allowed_hosts)
        self._logged_at: dict[str, float] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """要求を調べ、断るか、アプリに渡す。"""
        # 残りは、サーバーの起動と停止の通知（lifespan）だけ
        if scope["type"] not in {"http", "websocket"}:
            await self._app(scope, receive, send)
            return

        reason = self._find_rejection(Headers(scope=scope))
        if reason is None:
            await self._app(scope, receive, _forbid_framing(send))
            return

        self._log_rejection(reason)
        response: ASGIApp
        if scope["type"] == "websocket":
            # 接続を受け入れる前に閉じると、サーバーが 403 を返す
            response = WebSocketClose()
        else:
            # NiceGUI は、静的ファイルの応答に、断ったものも含めて長いキャッシュを許すヘッダーを付ける。
            # Vary がないと、断った応答を、ブラウザがアプリ自身の画面に使い回すおそれがある
            response = PlainTextResponse(
                "この要求は受け付けません。アプリを起動した PC のブラウザで、README にあるアドレスを開いてください。",
                status_code=403,
                headers={"Vary": "Origin"},
            )

        await response(scope, receive, send)

    def _find_rejection(self, headers: Headers) -> str | None:
        """断る理由の種類を返す。通してよければ None。"""
        hosts, origins = headers.getlist("host"), headers.getlist("origin")
        # 攻撃者の名前をこの PC のアドレスに向ける方法（DNS リバインディング）では、別のサイトの Origin と Host が
        # 一致する。そのため、Host が許可した名前であることを先に確かめる
        if len(hosts) != 1 or hosts[0] not in self._allowed_hosts:
            return "host_not_allowed"

        # アドレスを直接開いたときなどは Origin が付かないため、ない場合は通す
        if origins and origins != [f"http://{hosts[0]}"]:
            return "origin_not_allowed"

        return None

    def _log_rejection(self, reason: str) -> None:
        now = time.monotonic()
        if now - self._logged_at.get(reason, -math.inf) < LOG_INTERVAL_SECONDS:
            return

        self._logged_at[reason] = now
        # 受け取った Host・Origin・パスは、相手が自由に決められる文字なので書かない
        logger.warning("request rejected: reason=%s", reason)


def _forbid_framing(send: Send) -> Send:
    async def send_with_policy(message: Message) -> None:
        if message["type"] == "http.response.start":
            MutableHeaders(scope=message).append("Content-Security-Policy", "frame-ancestors 'none'")

        await send(message)

    return send_with_policy
