"""LAN への公開と PIN のテスト。アプリを実際に起動し、LAN の端末が送る形の要求を直接送って確かめる。

本物の LAN には公開しない。127.0.0.2 を PC の LAN のアドレス、127.0.0.3 を LAN の端末のアドレスの代わりに使う。
"""

import http.client
import json
import re
import socket
import time
from collections.abc import Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import pytest
from server_helpers import ACCEPTED, ENTRIES, HANDSHAKE, SOCKET_IO, STATIC_FILE, Reply, RunningApp, run_app

OWN, LAN, DEVICE = "127.0.0.1", "127.0.0.2", "127.0.0.3"
LAN_ENV = {"SES_LAN": "1", "SES_LAN_ADDRESS": LAN}
# 127.0.0.0/8 を LAN とみなし、PIN を、起動したときは 012345、作り直すたびに 100001、100002…にする
LAN_SETUP = """
import itertools, secrets
from ipaddress import IPv4Network
config.LAN_NETWORKS = (IPv4Network("127.0.0.0/8"),)
numbers = itertools.chain([12345], itertools.count(100001))
secrets.randbelow = lambda limit: next(numbers)
"""
PIN = "012345"
LOGIN = "/ses-login"
STOP_LIMIT_SECONDS = 10


@dataclass(frozen=True)
class Lan:
    """LAN に公開したアプリ。"""

    app: RunningApp

    @property
    def host(self) -> str:
        return f"{LAN}:{self.app.port}"

    def send(  # noqa: PLR0913  要求の部分を 1 つずつ変えて試す
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        *,
        body: bytes | None = None,
        host: str | None = None,
        origin: str | None = None,
        source: str = DEVICE,
        target: str = LAN,
    ) -> Reply:
        """要求を送る。省略した部分は、LAN の端末のブラウザが送る値にする。`{port}` はアプリのポートに置き換える。"""
        connection = http.client.HTTPConnection(target, self.app.port, timeout=30, source_address=(source, 0))
        try:
            connection.putrequest(method, path, skip_host=True)
            connection.putheader("Host", (host or self.host).format(port=self.app.port))
            if origin is not None:
                connection.putheader("Origin", origin.format(port=self.app.port))

            for name, value in (headers or {}).items():
                connection.putheader(name, value)

            if body is not None:
                connection.putheader("Content-Length", str(len(body)))

            connection.endheaders(body)
            response = connection.getresponse()
            return Reply(response.status, response.headers, b"" if response.status == 101 else response.read())
        finally:
            connection.close()

    def enter(self, pin: str, origin: str | None = f"http://{LAN}:{{port}}") -> Reply:
        """PIN の入力画面のフォームを送る。"""
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self.send("POST", LOGIN, headers, body=urlencode({"pin": pin}).encode(), origin=origin)

    def log_in(self) -> dict[str, str]:
        """正しい PIN を送り、以後の要求に付ける Cookie を返す。"""
        return {"Cookie": self.enter(PIN).headers["Set-Cookie"].partition(";")[0]}


@contextmanager
def run_lan_app(root: Path, setup: str = "", env: dict[str, str] | None = None) -> Generator[Lan]:
    with run_app(root, setup=LAN_SETUP + setup, env=LAN_ENV | (env or {})) as started:
        yield Lan(started)


@pytest.fixture(scope="module")
def lan(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lan]:
    """PIN を続けて間違えるテストでは使わない。"""
    with run_lan_app(tmp_path_factory.mktemp("lan")) as started:
        yield started


@pytest.fixture(scope="module")
def cookie(lan: Lan) -> dict[str, str]:
    return lan.log_in()


def can_connect(address: str, port: int) -> bool:
    try:
        socket.create_connection((address, port), timeout=5).close()
    except OSError:
        return False

    return True


def assert_only_pin_page(reply: Reply, method: str = "GET") -> None:
    """PIN の入力画面だけが返り、ブラウザが使い回さないことを確かめる。"""
    assert reply.status == 403
    assert reply.headers["Cache-Control"] is not None
    assert "*" in re.split(r",\s*", reply.headers["Vary"])
    assert reply.headers["Set-Cookie"] is None
    if method == "HEAD":
        return

    text = reply.body.decode()
    assert "<title>PIN の入力 - Solar Energy Studio</title>" in text
    assert len(text) < 3000
    for secret in ("nicegui", "sid", "solar-energy-studio", PIN):
        assert secret not in text


# 有効化


@pytest.mark.parametrize("env", [{}, {"SES_LAN": "0", "SES_LAN_ADDRESS": LAN}])
def test_lan_is_closed_unless_enabled(tmp_path: Path, env: dict[str, str]) -> None:
    with run_app(tmp_path, setup=LAN_SETUP, env=env) as started:
        assert can_connect(OWN, started.port)
        assert not can_connect(LAN, started.port)
        assert "スマホで開く" not in started.log


def test_only_this_computer_and_lan_address_are_listened_on(lan: Lan) -> None:
    assert can_connect(OWN, lan.app.port)
    assert can_connect(LAN, lan.app.port)
    # すべてのアドレスで待ち受けると、ここにも接続できる
    assert not can_connect("127.0.0.9", lan.app.port)


def test_address_shown_to_user_is_the_one_opened_to_lan(tmp_path: Path) -> None:
    """自宅ではないネットワークに公開していないかを、利用者が「スマホで開く」のアドレスで確かめられる。"""
    setup = """
create_access = app.LanAccess
def record_url(url):
    print("shown:", url, flush=True)
    return create_access(url)
app.LanAccess = record_url
"""
    with run_lan_app(tmp_path, setup) as started:
        assert f"shown: http://{LAN}:{started.app.port}/\n" in started.app.log
        assert can_connect(LAN, started.app.port)


def test_app_starts_only_for_this_computer_without_lan_address(tmp_path: Path) -> None:
    """ネットワークにつながっていなくても、起動した PC では使える。192.0.2.0/24 は、実在しないアドレス。"""
    setup = 'config.LAN_NETWORKS = (IPv4Network("192.0.2.0/24"),)'
    with run_lan_app(tmp_path, setup, {"SES_LAN_ADDRESS": "192.0.2.10"}) as started:
        started.app.wait_for("LAN でのこの PC のアドレスが分からないため、この PC からだけ開けます")
        assert not can_connect(LAN, started.app.port)
        assert started.send("GET", "/", host=f"{OWN}:{{port}}", source=OWN, target=OWN).status == 200


# 認証の前


@pytest.mark.parametrize("entry", ENTRIES)
def test_device_without_pin_gets_only_pin_page(lan: Lan, entry: str) -> None:
    method, path, headers = ENTRIES[entry]
    for origin in (None, f"http://{LAN}:{{port}}"):
        reply = lan.send(method, path, headers, origin=origin)
        if entry == "websocket":
            assert (reply.status, reply.body) == (403, b"")
        else:
            assert_only_pin_page(reply)


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "TRACE", "PROPFIND"])
@pytest.mark.parametrize(
    "path",
    [
        "/",
        "//",
        "/unknown",
        "/?x=/ses-login",
        "/ses-login/",
        "/ses-login/../",
        "//ses-login",
        "/SES-LOGIN",
        "/ses-login%00",
        "/%5Fnicegui/",
        "/favicon.ico",
        "/openapi.json",
        "http://127.0.0.1/ses-status",
        STATIC_FILE,
    ],
)
def test_every_method_and_path_needs_pin(lan: Lan, method: str, path: str) -> None:
    assert_only_pin_page(lan.send(method, path), method)


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "PUT", "DELETE"])
def test_login_address_without_submission_shows_form(lan: Lan, method: str) -> None:
    reply = lan.send(method, LOGIN)

    assert_only_pin_page(reply, method)
    assert "PIN が違います" not in reply.body.decode()


def test_known_session_number_is_useless_without_cookie(lan: Lan, cookie: dict[str, str]) -> None:
    """ほかの端末の、つながっている画面の番号を知っていても、受け取ることも送ることもできない。"""
    opened = lan.send("GET", SOCKET_IO + "polling", cookie)
    session = json.loads(opened.body[1:])["sid"]
    path = f"{SOCKET_IO}polling&sid={session}"

    assert_only_pin_page(lan.send("GET", path))
    assert_only_pin_page(lan.send("POST", path, body=b"40"))
    assert lan.send("GET", f"{SOCKET_IO}websocket&sid={session}", HANDSHAKE).status == 403
    # 断った要求で、つながっている画面の接続が切れていない
    assert lan.send("POST", path, cookie, body=b"40").body == b"OK"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "ses_lan=",
        "ses_lan=012345",
        "ses_lan=%ff",
        'ses_lan="\\377"',
        "ses_lan=é",
        "other=1; =; ;;",
        "SES_LAN={token}",
    ],
)
def test_other_cookie_is_not_accepted(lan: Lan, cookie: dict[str, str], value: str) -> None:
    sent = value.replace("{token}", cookie["Cookie"].partition("=")[2])

    assert_only_pin_page(lan.send("GET", "/", {"Cookie": sent}))
    assert lan.send("GET", SOCKET_IO + "websocket", HANDSHAKE | {"Cookie": sent}).status == 403


# 起動した PC


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("name", ["127.0.0.1", "localhost"])
def test_this_computer_needs_no_pin(lan: Lan, entry: str, name: str) -> None:
    method, path, headers = ENTRIES[entry]
    reply = lan.send(method, path, headers, host=f"{name}:{{port}}", source=OWN, target=OWN)

    status, content = ACCEPTED[entry]
    assert reply.status == status
    assert content in reply.body


@pytest.mark.parametrize(
    ("source", "host"),
    [
        pytest.param(DEVICE, OWN, id="forged host"),
        pytest.param(OWN, LAN, id="LAN address opened on this computer"),
    ],
)
@pytest.mark.parametrize("name", ["X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Forwarded-Host", "X-Forwarded-Proto"])
def test_exemption_needs_both_client_and_host(lan: Lan, source: str, host: str, name: str) -> None:
    headers = {name: "for=127.0.0.1" if name == "Forwarded" else "127.0.0.1"}
    target = LAN if source == DEVICE else OWN
    host = f"{host}:{{port}}"

    assert_only_pin_page(lan.send("GET", "/", headers, host=host, source=source, target=target))
    path = SOCKET_IO + "websocket"
    assert lan.send("GET", path, HANDSHAKE | headers, host=host, source=source, target=target).status == 403


def test_client_address_is_not_taken_from_header(tmp_path: Path) -> None:
    """Uvicorn は、信用する相手をこの環境変数でも変えられる。"""
    headers = {"X-Forwarded-For": OWN}
    with run_lan_app(tmp_path, env={"FORWARDED_ALLOW_IPS": "*"}) as started:
        assert_only_pin_page(started.send("GET", "/", headers, host=f"{OWN}:{{port}}"))
        sent = HANDSHAKE | headers
        assert started.send("GET", SOCKET_IO + "websocket", sent, host=f"{OWN}:{{port}}").status == 403


# PIN の照合


def test_correct_pin_opens_every_entry(lan: Lan) -> None:
    reply = lan.enter(PIN)

    assert (reply.status, reply.headers["Location"], reply.body) == (303, "/", b"")
    assert reply.headers["Cache-Control"] == "no-store"
    value, *attributes = reply.headers["Set-Cookie"].split("; ")
    assert re.fullmatch(r"ses_lan=[\w-]{43}", value)
    # HTTP では、Secure を付けるとブラウザが保存しない。期限がないと、ブラウザを閉じたときに消えることがある。
    # SameSite=Strict では、iPhone の Safari を終了して開き直したときに、送られないことを実機で確かめた
    assert sorted(attributes) == ["HttpOnly", "Max-Age=31536000", "Path=/", "SameSite=lax"]
    for entry, (method, path, headers) in ENTRIES.items():
        opened = lan.send(method, path, headers | {"Cookie": value}, origin=f"http://{LAN}:{{port}}")
        status, content = ACCEPTED[entry]
        assert opened.status == status, entry
        assert content in opened.body, entry


def test_data_is_not_left_in_browser(lan: Lan, cookie: dict[str, str]) -> None:
    for entry in ("page", "status", "polling", "upload"):
        method, path, headers = ENTRIES[entry]
        assert lan.send(method, path, headers | cookie).headers["Cache-Control"] == "no-store", entry

    # 家庭のデータを含まない静的ファイルは、読み込みを速くするため、残してよい
    assert "max-age" in lan.send("GET", STATIC_FILE, cookie).headers["Cache-Control"]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_login_address_leads_authenticated_device_to_app(lan: Lan, cookie: dict[str, str], method: str) -> None:
    """PIN の入力画面をブックマークした場合と、フォームを 2 度送った場合。"""
    reply = lan.send(method, LOGIN, cookie, body=b"pin=000000", origin=f"http://{LAN}:{{port}}")

    assert (reply.status, reply.headers["Location"]) == (303, "/")
    assert "failures=" not in lan.app.log


@pytest.mark.parametrize(
    "origin",
    [None, "", "null", "http://evil.example", f"https://{LAN}:{{port}}", f"http://{LAN}", f"http://{OWN}:{{port}}"],
)
def test_pin_from_other_site_is_not_checked(lan: Lan, origin: str | None) -> None:
    """正しい PIN でも認証せず、間違った PIN を送って入力を止めさせることもできない。"""
    for pin in (PIN, "000000"):
        reply = lan.enter(pin, origin)
        assert (reply.status, reply.headers["Set-Cookie"]) == (403, None)
        assert "この要求は受け付けません" in reply.body.decode()

    assert "failures=" not in lan.app.log


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    ("host", "origin"),
    [
        pytest.param(f"{LAN}:{{port}}", "http://evil.example", id="other site"),
        pytest.param(f"{LAN}:{{port}}", f"http://{LAN}:1", id="other port"),
        pytest.param(f"{LAN}:{{port}}", f"http://{OWN}:{{port}}", id="other address of this computer"),
        pytest.param("evil.example:{port}", "http://evil.example:{port}", id="DNS rebinding"),
        pytest.param("evil.example:{port}", None, id="other name"),
        pytest.param("127.0.0.9:{port}", None, id="other address"),
        pytest.param(LAN, None, id="no port"),
    ],
)
def test_other_site_is_rejected_on_authenticated_device(
    lan: Lan, cookie: dict[str, str], entry: str, host: str, origin: str | None
) -> None:
    method, path, headers = ENTRIES[entry]
    reply = lan.send(method, path, headers | cookie, host=host, origin=origin)

    assert reply.status == 403
    assert entry == "websocket" or "この要求は受け付けません" in reply.body.decode()


@pytest.mark.parametrize(("length", "status"), [(1024, 303), (1025, 400)])
def test_length_of_submission_is_limited(lan: Lan, length: int, status: int) -> None:
    body = f"pin={PIN}&x=".ljust(length, "x").encode()

    assert lan.send("POST", LOGIN, body=body, origin=f"http://{LAN}:{{port}}").status == status


@pytest.mark.parametrize("has_length", [True, False])
def test_large_submission_is_rejected_without_reading_all(lan: Lan, has_length: bool) -> None:
    """長さを先に知らせた場合と、少しずつ送る場合。どちらも、送り終える前に断る。"""
    with socket.create_connection((LAN, lan.app.port), timeout=30, source_address=(DEVICE, 0)) as connection:
        length = "Content-Length: 1000000000" if has_length else "Transfer-Encoding: chunked"
        head = f"POST {LOGIN} HTTP/1.1\r\nHost: {lan.host}\r\nOrigin: http://{lan.host}\r\n{length}\r\n\r\n"
        body = f"pin={PIN}&x=".ljust(1025, "x")
        connection.sendall((head + (body if has_length else f"{len(body):x}\r\n{body}\r\n")).encode())

        assert connection.recv(1000).startswith(b"HTTP/1.1 400 ")

    assert "failures=" not in lan.app.log


@pytest.mark.parametrize("body", [b"", b"pin", b"pin=", b"PIN=012345", b"\xff\xfe", b"pin=\xff", b"pin=%FF%00", b"{}"])
def test_malformed_submission_counts_as_wrong_pin(tmp_path_factory: pytest.TempPathFactory, body: bytes) -> None:
    with run_lan_app(tmp_path_factory.mktemp("malformed")) as started:
        reply = started.send("POST", LOGIN, body=body, origin=f"http://{LAN}:{{port}}")

        assert (reply.status, reply.headers["Set-Cookie"]) == (303, None)
        assert "lan pin rejected: failures=1" in started.app.log
        assert "Traceback" not in started.app.log


# 総当たりと再起動


def test_repeated_failures_stop_input_for_all_devices(tmp_path: Path) -> None:
    with run_lan_app(tmp_path) as started:
        cookie = started.log_in()

        failed = started.enter("000000")
        assert (failed.status, failed.headers["Location"]) == (303, f"{LOGIN}?failed")
        page = started.send("GET", f"{LOGIN}?failed")
        assert_only_pin_page(page)
        assert "PIN が違います" in page.body.decode()

        # 残り 4 回を、多数の端末から同時に試す
        with ThreadPoolExecutor(16) as pool:
            replies = list(pool.map(started.enter, ["000000"] * 40))

        assert {(reply.status, reply.headers["Set-Cookie"]) for reply in replies} == {(303, None)}
        assert started.app.log.count("lan pin rejected:") == 5
        assert started.app.log.count("lan pin regenerated: lock_seconds=30\n") == 1

        # 止めている間は、作り直した PIN でも通さず、いつ再開するかを示す
        for pin in (PIN, "100001"):
            assert started.enter(pin).headers["Set-Cookie"] is None

        locked = started.send("GET", "/")
        assert_only_pin_page(locked)
        assert re.search(r"あと (2\d|30) 秒たってから", locked.body.decode())
        assert "<form" not in locked.body.decode()
        assert started.app.log.count("lan pin rejected:") == 5

        # 認証済みの端末と、起動した PC は使い続けられる
        assert started.send("GET", "/", cookie).status == 200
        assert started.send("GET", "/", host=f"{OWN}:{{port}}", source=OWN, target=OWN).status == 200


def test_regenerated_pin_is_accepted_after_lock(tmp_path: Path) -> None:
    setup = "from solar_energy_studio import lan_access; lan_access.FIRST_LOCK_SECONDS = 1"
    with run_lan_app(tmp_path, setup) as started:
        for _ in range(5):
            started.enter("000000")

        time.sleep(1.1)

        assert started.enter("100001").headers["Location"] == "/"


def test_restart_requires_pin_again(tmp_path: Path) -> None:
    with run_lan_app(tmp_path) as first:
        cookie = first.log_in()
        assert first.send("GET", "/", cookie).status == 200

    with run_lan_app(tmp_path) as second:
        assert_only_pin_page(second.send("GET", "/", cookie))
        assert second.send("GET", SOCKET_IO + "websocket", HANDSHAKE | cookie).status == 403


# 起動と停止


def test_output_has_no_secret_or_address(tmp_path: Path) -> None:
    with run_lan_app(tmp_path) as started:
        cookie = started.log_in()["Cookie"]
        started.enter("000000")
        started.send("GET", "/", {"Cookie": cookie})
        started.app.wait_for("LAN のスマートフォンからも開けます")
        log = started.app.log

    assert "アドレスと PIN は、この PC の画面の「スマホで開く」で確かめてください" in log
    for secret in (PIN, cookie.partition("=")[2], LAN, DEVICE, "000000"):
        assert secret not in log


@pytest.mark.parametrize("env", [LAN_ENV, {}])
def test_second_launch_finds_app_opened_to_lan(lan: Lan, tmp_path: Path, env: dict[str, str]) -> None:
    with run_app(tmp_path, port=lan.app.port, setup=LAN_SETUP, env=env) as second:
        assert second.process.wait(30) == 0
        assert f"すでに起動しています。起動中の画面は http://{OWN}:{lan.app.port}/ で開けます" in second.log

    assert not (tmp_path / "data").exists()


def test_address_is_not_shown_when_listening_fails(tmp_path: Path) -> None:
    """空きを確かめた後で、LAN のアドレスのポートだけを、ほかのアプリが使い始めた場合。"""
    setup = LAN_SETUP + "app.is_port_free = lambda *_: True"
    with socket.create_server((LAN, 0)) as other:
        port = other.getsockname()[1]
        with pytest.raises(AssertionError) as caught, run_app(tmp_path, port=port, setup=setup, env=LAN_ENV):
            pass

    # run_app は、アプリが起動できずに終わると、端末の出力を添えて失敗する
    log = str(caught.value)
    assert f"起動できませんでした。ポート {port} を、ほかのアプリが使っているか" in log
    assert re.search(r"listen failed: error=(WSA)?EADDRINUSE\n", log)
    assert LAN not in log
    assert "スマホで開く" not in log


def test_lan_is_not_announced_when_address_has_gone(tmp_path: Path) -> None:
    """アドレスを確かめた後で、ネットワークが切れた場合。Windows と同じ標準の asyncio で確かめる。"""
    setup = """
import sys
sys.modules["uvloop"] = None
app.find_lan_address = lambda _: "192.0.2.10"
app.is_port_free = lambda *_: True
create_access, say, created = app.LanAccess, app.say, []
app.LanAccess = lambda url: created.append(create_access(url)) or created[0]
app.say = lambda message: say(f"{message} url={created[0].url}")
"""
    with run_lan_app(tmp_path, setup) as started:
        started.app.wait_for("LAN でのこの PC のアドレスが分からないため、この PC からだけ開けます")
        assert "起動し直してください。 url=None" in started.app.log
        assert "LAN のスマートフォンからも開けます" not in started.app.log
        assert started.send("GET", "/", host=f"{OWN}:{{port}}", source=OWN, target=OWN).status == 200


# 起動できないときは、run_app が端末の出力を添えて失敗する
CHECK_PORT = f"""
check = app.is_port_free
def check_lan(port, address):
    assert address == "{LAN}"
    print("LAN のアドレスも調べました", flush=True)
    return check(port, address)
app.is_port_free = check_lan
"""


def test_other_app_on_lan_address_is_detected(tmp_path: Path) -> None:
    """Windows では、ほかのアドレスなら割り当てられるため、LAN のアドレスも確かめないと気付けない。"""
    with (
        socket.create_server((LAN, 0)) as other,
        pytest.raises(AssertionError, match="LAN のアドレスも調べました"),
        run_app(tmp_path, port=other.getsockname()[1], setup=LAN_SETUP + CHECK_PORT, env=LAN_ENV),
    ):
        pass


def test_interrupt_stops_server_while_devices_are_connected(tmp_path: Path) -> None:
    with run_lan_app(tmp_path) as started:
        cookie = started.log_in()
        connections = [http.client.HTTPConnection(LAN, started.app.port, timeout=30) for _ in range(3)]
        websocket, polling, submission = connections
        websocket.request("GET", SOCKET_IO + "websocket", headers=HANDSHAKE | cookie)
        assert websocket.getresponse().status == 101
        session = json.loads(started.send("GET", SOCKET_IO + "polling", cookie).body[1:])["sid"]
        # 送るものができるまで、サーバーは応答を待たせる
        polling.request("GET", f"{SOCKET_IO}polling&sid={session}", headers=cookie)
        # 本文を送り終えない、認証していない端末
        submission.putrequest("POST", LOGIN)
        submission.putheader("Origin", f"http://{started.host}")
        submission.putheader("Content-Length", "10")
        submission.endheaders(b"pin=")
        time.sleep(0.5)

        started.app.interrupt()

        assert started.app.process.wait(STOP_LIMIT_SECONDS) == 0
        assert "停止しました。" in started.app.log
        assert "Traceback" not in started.app.log
        for connection in connections:
            connection.close()


def test_unfinished_submission_is_given_up(lan: Lan) -> None:
    with socket.create_connection((LAN, lan.app.port), timeout=10, source_address=(DEVICE, 0)) as connection:
        head = f"POST {LOGIN} HTTP/1.1\r\nHost: {lan.host}\r\nOrigin: http://{lan.host}\r\nContent-Length: 11\r\n\r\n"
        connection.sendall(f"{head}pin={PIN}".encode())

        reply = connection.recv(1000)

    assert reply.startswith(b"HTTP/1.1 400 ")
    assert b"set-cookie" not in reply.lower()
