"""LAN のほかの端末に求める PIN の照合と、この PC の LAN のアドレスの取得。

PIN と認証済みの印は、起動ごとに作り直し、メモリにだけ置く。ファイル、ログ、端末、例外、URL に出さない。
"""

import hmac
import logging
import math
import secrets
import socket
import time
from collections.abc import Callable
from ipaddress import IPv4Address

from starlette.datastructures import Headers
from starlette.types import Scope

from solar_energy_studio.config import is_lan_address

PIN_DIGITS = 6
# この回数続けて間違えたら入力を止め、正しい PIN が入るまで、次に間違えるたびに、止める時間を倍にする
MAX_FAILURES = 5
FIRST_LOCK_SECONDS = 30
MAX_LOCK_SECONDS = 2 * 60 * 60
# 経路を調べるための宛先。文書での例のために予約された、実在しないアドレス（RFC 5737）
_ROUTE_PROBE = ("192.0.2.1", 9)

logger = logging.getLogger(__name__)


class LanAccess:
    """PIN と、間違えた回数と、認証済みの印を管理する。

    間違えた回数と止める時間は、すべての端末で共通にする。端末ごとに数えると、アドレスを変えて試し続けられるため。
    サーバーのイベントループからだけ使う。`verify` は途中で待たないため、並列の要求でも 1 つずつ数える。

    Attributes:
        url: LAN の端末で開くアドレス。この PC の LAN のアドレスが分からなければ None。
        token: 認証した端末に渡す印。起動ごとに変わるため、起動し直すと、すべての端末で認証が必要になる。
    """

    def __init__(self, url: str | None, clock: Callable[[], float] = time.monotonic) -> None:
        """PIN と印を作る。

        Args:
            url: LAN の端末で開くアドレス。
            clock: 経過した秒数を返す関数。
        """
        self.url = url
        self.token = secrets.token_urlsafe(32)
        self._clock = clock
        self._pin = _create_pin()
        self._failures = 0
        self._locked_until = clock()

    @property
    def pin(self) -> str:
        """現在の PIN。起動した PC の画面にだけ表示する。"""
        return self._pin

    @property
    def locked_seconds(self) -> int:
        """PIN の入力を止めている残りの秒数。止めていなければ 0。"""
        return max(0, math.ceil(self._locked_until - self._clock()))

    def verify(self, submitted: str) -> bool:
        """PIN が正しいかを返す。入力を止めている間は、照合せず、回数にも数えずに断る。"""
        if self.locked_seconds:
            return False

        if _is_same(submitted, self._pin):
            self._failures = 0
            logger.info("lan login accepted")
            return True

        self._failures += 1
        logger.warning("lan pin rejected: failures=%d", self._failures)
        if self._failures >= MAX_FAILURES:
            seconds = min(FIRST_LOCK_SECONDS * 2 ** (self._failures - MAX_FAILURES), MAX_LOCK_SECONDS)
            self._locked_until = self._clock() + seconds
            self._pin = _create_pin()
            logger.warning("lan pin regenerated: lock_seconds=%d", seconds)

        return False

    def is_authenticated(self, token: str | None) -> bool:
        """端末が送ってきた印が、この起動で渡したものかを返す。"""
        return token is not None and _is_same(token, self.token)


def is_own_computer(scope: Scope) -> bool:
    """アプリを起動した PC のブラウザからの接続かを返す。

    接続元のアドレスだけでは、同じ PC で動く転送などのプログラムを通った接続と、Host だけでは、値を偽った接続と
    見分けられないため、両方を確かめる。相手が自由に決められる X-Forwarded-For などは使わない。
    """
    client, hosts = scope.get("client"), Headers(scope=scope).getlist("host")
    return (
        client is not None
        and client[0] == "127.0.0.1"
        and len(hosts) == 1
        and hosts[0].partition(":")[0] in {"127.0.0.1", "localhost"}
    )


def find_lan_address(requested: str | None) -> str | None:
    """LAN での、この PC のアドレスを返す。

    指定がないときは、自宅の LAN かどうかを見分けられない。プライベート アドレスを割り当てる VPN の接続中なら、
    VPN でのアドレスを返すことがある。

    Args:
        requested: 設定で指定されたアドレス。なければ、外への通信に使われるアドレスを選ぶ。

    Returns:
        アドレス。ネットワークにつながっていない、LAN のアドレスではない、この PC にないなどで使えなければ None。
    """
    address = requested or _find_route_address()
    if address is None or not is_lan_address(IPv4Address(address)):
        return None

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            # 番号を 0 にすると、空いているポートが使われるため、失敗するのは、この PC にないアドレスのとき
            probe.bind((address, 0))
        except OSError:
            return None

    return address


def _find_route_address() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # UDP では、OS が経路と送信元のアドレスを決めるだけで、何も送らない
            probe.connect(_ROUTE_PROBE)
        except OSError:
            return None

        return str(probe.getsockname()[0])


def _create_pin() -> str:
    return f"{secrets.randbelow(10**PIN_DIGITS):0{PIN_DIGITS}d}"


def _is_same(received: str, expected: str) -> bool:
    # 一致した文字数が、かかる時間から分からないように比べる。文字列のままでは、ASCII 以外を渡すと例外になる
    return hmac.compare_digest(received.encode("utf-8", "surrogatepass"), expected.encode())
