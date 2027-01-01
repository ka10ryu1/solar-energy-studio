"""PIN の照合、起動した PC の見分け方、LAN のアドレスの取得のテスト。"""

import logging
import socket
from ipaddress import IPv4Network
from typing import Any

import pytest

from solar_energy_studio import config
from solar_energy_studio.lan_access import LanAccess, find_lan_address, is_own_computer

LAN_URL = "http://192.168.0.10:8080/"


class Clock:
    """テストで進める時計。"""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def access(clock: Clock) -> LanAccess:
    return LanAccess(LAN_URL, clock)


def wrong(access: LanAccess) -> str:
    """今の PIN とは違う 6 桁の数字を返す。"""
    return "000000" if access.pin != "000000" else "000001"


def fail(access: LanAccess, times: int) -> None:
    for _ in range(times):
        assert not access.verify(wrong(access))


def test_pin_is_six_digits_and_differs_for_each_start() -> None:
    accesses = [LanAccess(LAN_URL) for _ in range(20)]

    assert all(len(item.pin) == 6 and item.pin.isascii() and item.pin.isdigit() for item in accesses)
    assert len({item.pin for item in accesses}) > 15
    assert len({item.token for item in accesses}) == 20


def test_small_number_keeps_leading_zeros(monkeypatch: pytest.MonkeyPatch) -> None:
    limits: list[int] = []

    def record(limit: int) -> int:
        limits.append(limit)
        return 7

    monkeypatch.setattr("secrets.randbelow", record)

    assert LanAccess(LAN_URL).pin == "000007"
    assert limits == [1_000_000]


def test_only_current_pin_is_accepted(access: LanAccess) -> None:
    for submitted in ("", access.pin[:5], access.pin + "0", "１２３４５６"):
        assert not access.verify(submitted)

    assert access.verify(access.pin)


def test_input_stops_at_fifth_failure_in_a_row(access: LanAccess, clock: Clock) -> None:
    first_pin = access.pin
    fail(access, 4)
    assert (access.pin, access.locked_seconds) == (first_pin, 0)

    fail(access, 1)
    assert access.pin != first_pin
    assert access.locked_seconds == 30

    # 止めている間は、正しい PIN でも通さない。回数にも数えないので、止める時間は延びない
    clock.now += 29.9
    assert not access.verify(access.pin)
    assert access.locked_seconds == 1

    clock.now += 0.1
    assert access.locked_seconds == 0
    assert not access.verify(first_pin)
    assert access.locked_seconds == 60


def test_lock_doubles_up_to_two_hours(access: LanAccess, clock: Clock) -> None:
    fail(access, 4)
    seconds, pins = [], []
    for _ in range(11):
        fail(access, 1)
        seconds.append(access.locked_seconds)
        pins.append(access.pin)
        clock.now += access.locked_seconds

    assert seconds == [30, 60, 120, 240, 480, 960, 1920, 3840, 7200, 7200, 7200]
    assert len(set(pins)) > 8


def test_correct_pin_resets_failures_and_lock(access: LanAccess, clock: Clock) -> None:
    fail(access, 5)
    clock.now += 30
    fail(access, 1)
    clock.now += 60
    assert access.verify(access.pin)

    fail(access, 4)
    assert access.locked_seconds == 0
    fail(access, 1)
    assert access.locked_seconds == 30


def test_devices_stay_authenticated_after_pin_is_regenerated(access: LanAccess) -> None:
    token = access.token
    fail(access, 5)

    assert access.is_authenticated(token)
    for other in (None, "", token[:-1], token + "a", access.pin, "é" * 43, LanAccess(LAN_URL).token):
        assert not access.is_authenticated(other)


def test_log_has_no_secret(access: LanAccess, clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    pins = [access.pin]
    fail(access, 4)
    access.verify("987654" if access.pin != "987654" else "987653")
    clock.now += 30
    pins.append(access.pin)
    access.verify(access.pin)

    assert [record.getMessage() for record in caplog.records] == [
        *(f"lan pin rejected: failures={count}" for count in range(1, 6)),
        "lan pin regenerated: lock_seconds=30",
        "lan login accepted",
    ]
    assert not any(secret in caplog.text for secret in (*pins, "98765", access.token))


@pytest.mark.parametrize(
    ("client", "hosts", "expected"),
    [
        (("127.0.0.1", 50000), ["127.0.0.1:8080"], True),
        (("127.0.0.1", 50000), ["localhost:8080"], True),
        pytest.param(("127.0.0.1", 50000), ["192.168.0.10:8080"], False, id="forwarded on this computer"),
        pytest.param(("192.168.0.20", 50000), ["127.0.0.1:8080"], False, id="forged host"),
        pytest.param(("192.168.0.10", 50000), ["192.168.0.10:8080"], False, id="own LAN address"),
        pytest.param(("127.0.0.1", 50000), ["127.0.0.1.evil.example:8080"], False, id="name with own prefix"),
        pytest.param(("127.0.0.1", 50000), ["127.0.0.1:8080", "127.0.0.1:8080"], False, id="repeated host"),
        pytest.param(("127.0.0.1", 50000), [], False, id="no host"),
        pytest.param(None, ["127.0.0.1:8080"], False, id="unknown client"),
    ],
)
def test_own_computer_needs_both_client_and_host(
    client: tuple[str, int] | None, hosts: list[str], expected: bool
) -> None:
    headers = [(b"host", host.encode()) for host in hosts]
    headers += [(b"x-forwarded-for", b"127.0.0.1"), (b"x-forwarded-host", b"127.0.0.1:8080")]

    assert is_own_computer({"type": "http", "client": client, "headers": headers}) is expected


def test_address_of_this_computer_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "LAN_NETWORKS", (IPv4Network("127.0.0.0/8"),))

    assert find_lan_address("127.0.0.2") == "127.0.0.2"


@pytest.mark.parametrize("error", [None, OSError("unreachable")])
@pytest.mark.parametrize("address", ["127.0.0.1", "8.8.8.8", "169.254.1.1", "100.64.0.1"])
def test_address_outside_lan_is_not_selected(
    monkeypatch: pytest.MonkeyPatch, address: str, error: OSError | None
) -> None:
    """ネットワークにつながっていないか、VPN などの、LAN ではないアドレスが選ばれた場合。"""

    def connect(_: Any, __: Any) -> None:
        if error is not None:
            raise error

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "getsockname", lambda _: (address, 50000))
    # この PC にないアドレスだから断られた、とならないようにする
    monkeypatch.setattr(socket.socket, "bind", lambda *_: None)

    assert find_lan_address(None) is None


def test_requested_address_is_used_instead_of_route(monkeypatch: pytest.MonkeyPatch) -> None:
    """VPN の接続中で、外への通信に VPN のアドレス（プライベート アドレス）が使われる場合。"""
    monkeypatch.setattr(socket.socket, "connect", lambda *_: None)
    monkeypatch.setattr(socket.socket, "getsockname", lambda _: ("10.8.0.2", 50000))
    monkeypatch.setattr(socket.socket, "bind", lambda *_: None)

    assert find_lan_address("192.168.0.10") == "192.168.0.10"
    # 自宅の LAN と見分けられないことは、文書に残るリスクとして書いてある
    assert find_lan_address(None) == "10.8.0.2"


def test_address_of_lan_route_is_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    kinds: list[int] = []
    monkeypatch.setattr(socket.socket, "connect", lambda self, _: kinds.append(self.type))
    monkeypatch.setattr(socket.socket, "getsockname", lambda _: ("192.168.0.10", 50000))
    monkeypatch.setattr(socket.socket, "bind", lambda *_: None)

    assert find_lan_address(None) == "192.168.0.10"
    # TCP では、調べるだけで外に接続してしまう
    assert kinds == [socket.SOCK_DGRAM]


def test_address_of_other_computer_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """割り当てが変わって、設定したアドレスがこの PC のものではなくなった場合。文書での例のためのアドレスを使う。"""
    monkeypatch.setattr(config, "LAN_NETWORKS", (IPv4Network("192.0.2.0/24"),))

    assert find_lan_address("192.0.2.10") is None
