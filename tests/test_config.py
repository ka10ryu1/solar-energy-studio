from pathlib import Path

import pytest

from solar_energy_studio import config
from solar_energy_studio.config import ConfigError, load_app_config, load_env_file

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("environ", [{}, {"SES_DATA_DIR": ""}, {"SES_DATA_DIR": "  "}])
def test_data_dir_defaults_to_repository_data(environ: dict[str, str]) -> None:
    assert load_app_config(environ).data_dir == REPOSITORY_ROOT / "data"


def test_absolute_data_dir_is_used_as_is(tmp_path: Path) -> None:
    assert load_app_config({"SES_DATA_DIR": f" {tmp_path} "}).data_dir == tmp_path


def test_relative_data_dir_is_based_on_repository_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)

    assert load_app_config({"SES_DATA_DIR": "data/demo"}).data_dir == REPOSITORY_ROOT / "data" / "demo"


def test_database_is_in_data_dir(tmp_path: Path) -> None:
    config = load_app_config({"SES_DATA_DIR": str(tmp_path)})

    assert config.database_path == tmp_path / "solar-energy.sqlite3"


def test_home_in_data_dir_is_expanded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows ではこちらが参照される

    assert load_app_config({"SES_DATA_DIR": "~/solar-data"}).data_dir == tmp_path / "solar-data"


def test_loading_config_does_not_create_data_dir(tmp_path: Path) -> None:
    data_dir = tmp_path / "missing"

    assert load_app_config({"SES_DATA_DIR": str(data_dir)}).data_dir == data_dir
    assert not data_dir.exists()


def test_env_file_value_is_used_when_variable_is_not_set(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SES_DATA_DIR")
    env_file = tmp_path / "custom.env"
    env_file.write_text(f"SES_DATA_DIR={tmp_path / '電力 データ'}\n", encoding="utf-8")

    load_env_file(env_file)

    assert load_app_config().data_dir == tmp_path / "電力 データ"


def test_environment_variable_takes_precedence_over_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SES_DATA_DIR", str(tmp_path / "from-environ"))
    env_file = tmp_path / ".env"
    env_file.write_text(f"SES_DATA_DIR={tmp_path / 'from-file'}\n", encoding="utf-8")

    load_env_file(env_file)

    assert load_app_config().data_dir == tmp_path / "from-environ"


def test_default_env_file_is_in_project_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SES_DATA_DIR")
    # 開発者の .env を読まないよう、プロジェクトの場所を一時フォルダに差し替える
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    (tmp_path / ".env").write_text(f"SES_DATA_DIR={tmp_path / 'from-default-file'}\n", encoding="utf-8")

    load_env_file()

    assert load_app_config().data_dir == tmp_path / "from-default-file"


def test_missing_env_file_is_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SES_DATA_DIR")

    load_env_file(tmp_path / "missing.env")

    assert load_app_config().data_dir == REPOSITORY_ROOT / "data"


@pytest.mark.parametrize(
    ("environ", "port"),
    [
        ({}, 8080),
        ({"SES_PORT": ""}, 8080),
        ({"SES_PORT": " "}, 8080),
        ({"SES_PORT": " 1024 "}, 1024),
        ({"SES_PORT": "65535", "SES_DATA_DIR": "data/demo"}, 65535),
    ],
)
def test_port(environ: dict[str, str], port: int) -> None:
    assert load_app_config(environ).port == port


@pytest.mark.parametrize(
    "value",
    ["0", "80", "1023", "65536", "-8080", "+8080", "8080.0", "8_080", "８０８０", "abc", "8080 8081", "9" * 5000],
)
def test_invalid_port_is_rejected(value: str) -> None:
    with pytest.raises(ConfigError, match=r"SES_PORT には、1024 から 65535 までの整数") as caught:
        load_app_config({"SES_PORT": value})

    assert value not in str(caught.value).replace("1024", "").replace("65535", "")


@pytest.mark.parametrize(
    ("environ", "is_enabled"),
    [({}, False), ({"SES_LAN": ""}, False), ({"SES_LAN": "0"}, False), ({"SES_LAN": " 1 "}, True)],
)
def test_lan_is_enabled_only_when_requested(environ: dict[str, str], is_enabled: bool) -> None:
    assert load_app_config(environ).is_lan_enabled is is_enabled


@pytest.mark.parametrize("value", ["true", "yes", "on", "１", "2", "01", "1 1", "secret"])
def test_invalid_lan_setting_is_rejected(value: str) -> None:
    with pytest.raises(ConfigError, match=r"SES_LAN には、LAN に公開するなら 1 を") as caught:
        load_app_config({"SES_LAN": value})

    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    "value",
    ["10.0.0.0", "10.255.255.255", "172.16.0.1", "172.31.255.254", "192.168.0.10", " 192.168.255.254 "],
)
def test_lan_address(value: str) -> None:
    assert load_app_config({"SES_LAN_ADDRESS": value}).lan_address == value.strip()


@pytest.mark.parametrize("environ", [{}, {"SES_LAN_ADDRESS": " "}])
def test_lan_address_can_be_omitted(environ: dict[str, str]) -> None:
    assert load_app_config(environ).lan_address is None


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("127.0.0.1", id="loopback"),
        pytest.param("0.0.0.1", id="this network"),
        pytest.param("8.8.8.8", id="global"),
        pytest.param("9.255.255.255", id="before 10"),
        pytest.param("11.0.0.0", id="after 10"),
        pytest.param("172.15.255.255", id="before 172.16"),
        pytest.param("172.32.0.0", id="after 172.31"),
        pytest.param("192.167.255.255", id="before 192.168"),
        pytest.param("192.169.0.0", id="after 192.168"),
        pytest.param("169.254.1.1", id="link local"),
        pytest.param("100.64.0.1", id="carrier or VPN"),
        pytest.param("224.0.0.1", id="multicast"),
        pytest.param("255.255.255.255", id="broadcast"),
        pytest.param("fd00::1", id="IPv6"),
        pytest.param("::ffff:192.168.0.10", id="IPv4 in IPv6"),
        pytest.param("192.168.9", id="short"),
        pytest.param("192.168.0.010", id="leading zero"),
        pytest.param("192.168.0.10:8080", id="port"),
        pytest.param("192.168.0.0/24", id="network"),
        pytest.param("１９２.168.0.10", id="full width"),
        pytest.param("secret-name", id="name"),
    ],
)
def test_invalid_lan_address_is_rejected(value: str) -> None:
    with pytest.raises(ConfigError, match=r"SES_LAN_ADDRESS には、LAN でのこの PC のアドレスを") as caught:
        load_app_config({"SES_LAN_ADDRESS": value})

    assert value not in str(caught.value)
    # 元の例外を表示すると、設定された値が出る
    assert caught.value.__context__ is None


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_env_file_saved_by_notepad_is_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, encoding: str) -> None:
    """Windows のメモ帳では、BOM 付きの UTF-8 でも保存できる。先頭の行も読めることを確かめる。"""
    monkeypatch.delenv("SES_PORT")
    (tmp_path / ".env").write_bytes("SES_PORT=8123\r\n# 日本語\r\n".encode(encoding))

    load_env_file(tmp_path / ".env")

    assert load_app_config().port == 8123


@pytest.mark.parametrize("encoding", ["cp932", "utf-16"])
def test_env_file_in_other_encoding_is_rejected(tmp_path: Path, encoding: str) -> None:
    (tmp_path / ".env").write_bytes("# 日本語の説明\r\nSES_PORT=8123\r\n".encode(encoding))

    with pytest.raises(ConfigError, match="文字コードを UTF-8 にして保存し直してください"):
        load_env_file(tmp_path / ".env")
