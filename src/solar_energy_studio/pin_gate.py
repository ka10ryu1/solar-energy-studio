"""認証していない LAN の端末からの接続を、アプリの入口で止め、PIN の入力画面だけを返す。"""

import asyncio
import math
from http import HTTPStatus
from urllib.parse import parse_qs

from starlette.datastructures import MutableHeaders
from starlette.requests import ClientDisconnect, HTTPConnection, Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from solar_energy_studio.lan_access import PIN_DIGITS, LanAccess, is_own_computer

LOGIN_PATH = "/ses-login"
COOKIE_NAME = "ses_lan"
# 印はアプリを止めると使えなくなる。期限を付けないと、ブラウザを閉じたときに消えることがあるため、長めに付ける
COOKIE_SECONDS = 365 * 24 * 60 * 60
MAX_BODY_BYTES = 1024
# PIN だけの本文は、すぐに届く。アプリを止めるときに要求を待つ上限（3 秒）より短くし、送り終えない端末が残っていても、
# 打ち切りのエラーを出さずに止まれるようにする
BODY_TIMEOUT_SECONDS = 2.0
_MINUTE_SECONDS = 60
# 送った後の画面を読み込み直しても、同じ PIN をもう一度送らないように、結果は別の GET で表示する
_FAILED_QUERY = "failed"

# 中身は固定で、受け取った文字を入れない
_PAGE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>PIN の入力 - Solar Energy Studio</title>
<style>
:root { color-scheme: light dark; --surface: #ffffff; --text: #1f1f1f; --line: #767676; --notice: #b3261e; }
@media (prefers-color-scheme: dark) {
  :root { --surface: #121212; --text: #f0f0f0; --line: #9e9e9e; --notice: #ffb4ab; } }
* { box-sizing: border-box; }
body { margin: 0; padding: 32px 20px; background: var(--surface); color: var(--text);
  font: 17px/1.7 system-ui, sans-serif; -webkit-text-size-adjust: 100%; }
main { max-width: 24rem; margin: 0 auto; }
h1 { margin: 0 0 16px; font-size: 20px; }
p { margin: 0 0 16px; }
.notice { border-left: 4px solid var(--notice); padding-left: 12px; font-weight: 700; }
label { display: block; font-weight: 700; }
input, button { width: 100%; min-height: 52px; margin: 8px 0 16px; border: 2px solid var(--line); border-radius: 8px;
  background: var(--surface); color: var(--text); font: inherit; }
input { font-size: 28px; letter-spacing: 0.3em; text-align: center; }
button { border-color: var(--text); background: var(--text); color: var(--surface); font-weight: 700; }
a { color: inherit; }
</style>
</head>
<body>
<main>
<h1>Solar Energy Studio</h1>
{content}
</main>
</body>
</html>
"""
_FORM = f"""<p>アプリを起動した PC の画面で「スマホで開く」を押し、表示された PIN を入力してください。</p>
<form method="post" action="{LOGIN_PATH}">
<label for="pin">PIN（数字 {PIN_DIGITS} 桁）</label>
<input id="pin" name="pin" type="text" inputmode="numeric" autocomplete="off" required autofocus
  pattern="[0-9]{{{PIN_DIGITS}}}" maxlength="{PIN_DIGITS}" title="数字 {PIN_DIGITS} 桁">
<button type="submit">開く</button>
</form>"""
_FAILED = '<p class="notice" role="alert">PIN が違います。</p>\n'
_LOCKED = """<p class="notice" role="alert">PIN の間違いが続いたため、入力を止めています。</p>
<p>あと{wait}たってから、<a href="/">この画面を開き直して</a>ください。PIN は作り直しました。
PC の画面の「スマホで開く」で、新しい PIN を確かめてください。</p>"""


class PinGate:
    """起動した PC のブラウザと、認証した端末だけを通す ASGI ミドルウェア。

    守る経路を並べず、通してよいと確かめた接続以外は、経路や方法にかかわらず、すべて断る。
    Host と Origin の検査（`RequestGuard`）を通った要求を受け取る前提で作ってある。
    """

    def __init__(self, app: ASGIApp, access: LanAccess) -> None:
        """検査を通った要求を渡す先と、PIN を照合する相手を決める。"""
        self._app = app
        self._access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """要求を調べ、アプリに渡すか、PIN の入力画面を返すか、断る。"""
        # サーバーの起動と停止の通知で、端末からは送れない
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return

        is_allowed = is_own_computer(scope) or self._is_authenticated(scope)
        if scope["type"] != "http":
            # 接続を受け入れる前に閉じると、サーバーが 403 を返す
            await (self._app if is_allowed else WebSocketClose())(scope, receive, send)
        elif scope["path"] == LOGIN_PATH:
            response = RedirectResponse("/", HTTPStatus.SEE_OTHER) if is_allowed else await self._login(scope, receive)
            await _forbid_cache(response)(scope, receive, send)
        elif is_allowed:
            await self._app(scope, receive, _forbid_storing(send))
        else:
            await _forbid_cache(self._build_page())(scope, receive, send)

    def _is_authenticated(self, scope: Scope) -> bool:
        return self._access.is_authenticated(HTTPConnection(scope).cookies.get(COOKIE_NAME))

    async def _login(self, scope: Scope, receive: Receive) -> Response:
        """PIN を照合し、正しければ、認証済みの印を渡す。"""
        request = Request(scope, receive)
        if request.method != "POST":
            return self._build_page(has_failed=request.url.query == _FAILED_QUERY)

        # ブラウザは、POST に必ず Origin を付ける。値が自分のものかは、RequestGuard が確かめている。ない要求は、
        # 別のサイトからかどうかを確かめられないため断る
        if "origin" not in request.headers:
            return PlainTextResponse("この要求は受け付けません。", HTTPStatus.FORBIDDEN)

        body = await _read_body(request)
        if body is None:
            return PlainTextResponse("この要求は受け付けません。", HTTPStatus.BAD_REQUEST)

        if not self._access.verify(parse_qs(body.decode("latin-1")).get("pin", [""])[0].strip()):
            return RedirectResponse(f"{LOGIN_PATH}?{_FAILED_QUERY}", HTTPStatus.SEE_OTHER)

        response = RedirectResponse("/", HTTPStatus.SEE_OTHER)
        # HTTP で使うため、secure は付けられない。付けると、ブラウザが保存しない。
        # samesite を strict にすると、iPhone の Safari は、終了した後に復元したタブで送らず、PIN の入力に戻ってしまう
        response.set_cookie(
            COOKIE_NAME, self._access.token, max_age=COOKIE_SECONDS, path="/", httponly=True, samesite="lax"
        )
        return response

    def _build_page(self, has_failed: bool = False) -> Response:
        seconds = self._access.locked_seconds
        if seconds:
            content = _LOCKED.replace("{wait}", format_wait(seconds))
        else:
            content = _FAILED + _FORM if has_failed else _FORM

        # 401 には、ブラウザの標準の認証の方法を示すヘッダーが要るため、403 にする。NiceGUI の画面は、つなぎ直しを
        # 403 で断られると、読み込み直して、この画面に変わる
        return HTMLResponse(
            _PAGE.replace("{content}", content),
            HTTPStatus.FORBIDDEN,
            {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'"},
        )


def format_wait(seconds: int) -> str:
    """待つ時間を「30 秒」か「2 分」の形で返す。分は切り上げる。"""
    return f" {seconds} 秒" if seconds < _MINUTE_SECONDS else f"約 {math.ceil(seconds / _MINUTE_SECONDS)} 分"


async def _read_body(request: Request) -> bytes | None:
    """本文を返す。長すぎるか、時間内に届き終わらなければ、残りを読まずに None を返す。"""
    body = b""
    try:
        async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                body += chunk
                if len(body) > MAX_BODY_BYTES:
                    return None
    except TimeoutError, ClientDisconnect:
        # 途中までの本文では照合しない
        return None

    return body


def _forbid_cache(response: Response) -> Response:
    """認証の前の応答を、ブラウザが、認証した後の画面に使い回さないようにする。

    NiceGUI は、静的ファイルの経路の応答に、長いキャッシュを許すヘッダーを上書きする。残っても使われないよう、
    `Vary: *`（どの要求にも使い回せないことを表す）も付ける。
    """
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "*"
    return response


def _forbid_storing(send: Send) -> Send:
    """アプリの応答を、ブラウザに残させない。静的ファイルでは、NiceGUI が、長いキャッシュの指定に上書きする。"""

    async def send_without_storing(message: Message) -> None:
        if message["type"] == "http.response.start":
            MutableHeaders(scope=message)["Cache-Control"] = "no-store"

        await send(message)

    return send_without_storing
