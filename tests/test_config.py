from pathlib import Path

import pytest

from solar_energy_studio import config
from solar_energy_studio.config import load_app_config, load_env_file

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
