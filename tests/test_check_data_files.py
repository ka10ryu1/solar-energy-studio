"""scripts/check-data-files.sh を、一時的な Git リポジトリに対して実行して検証する。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY_ROOT / "scripts" / "check-data-files.sh"

DATA_FILES = [
    "power.csv",
    "docs/太陽光.csv",
    "power.csv.gz",
    "power.xls",
    "power.xls.bak",
    "power.xlsx",
    "power.xlsx.bak",
    "power.csv~",
    "app.db",
    "app.db-wal",
    "app.db.bak",
    "app.db3",
    "app.db3-wal",
    "app.db3.bak",
    "app.sqlite",
    "app.sqlite-journal",
    "app.sqlite.bak",
    "app.sqlite3",
    "app.sqlite3-shm",
    "app.sqlite3.bak",
    "data/readme.txt",
    "data",
    "tests/power.csv",
    "tests/fixtures-real/power.csv",
    "src/tests/fixtures/power.csv",
]
# Windows で作ったファイルは拡張子が大文字のことがある
DATA_FILES += [path.upper() for path in DATA_FILES] + ["power.Csv", "power.CSV.gz"]

OTHER_FILES = [
    "src/solar_energy_studio/csv.py",
    "src/solar_energy_studio/data/loader.py",
    "docs/database.md",
    # データファイルの拡張子で始まる、別の拡張子
    "docs/a.csvw",
    "docs/a.xlst",
    "docs/a.xlsxa",
    "docs/a.dbml",
    "docs/a.db3a",
    "docs/a.sqlitea",
    "docs/a.sqlite3a",
]


class GitRepository:
    def __init__(self, root: Path) -> None:
        self.root = root
        # GIT_DIR などを引き継ぐと実際のリポジトリを操作しうるため、必要な変数だけを渡す
        self._env = {
            "PATH": os.environ["PATH"],
            "HOME": str(root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit("README.md")

    def run(self, *command: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        executable = shutil.which(command[0])
        assert executable is not None
        return subprocess.run(  # noqa: S603  テスト内で決めたコマンドだけを実行する
            [executable, *command[1:]],
            cwd=self.root,
            env=self._env,
            check=check,
            capture_output=True,
            encoding="utf-8",
        )

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self.run("git", *args, check=check)

    def write(self, path: str) -> None:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("架空のデータ\n", encoding="utf-8")
        self.git("add", "--force", "--", path)

    def commit(self, path: str) -> None:
        self.write(path)
        self.git("commit", "--quiet", "--message", f"add {path}")

    def remove(self, path: str) -> None:
        self.git("rm", "--quiet", "--", path)
        self.git("commit", "--quiet", "--message", f"remove {path}")

    def check_data_files(self) -> subprocess.CompletedProcess[str]:
        return self.run("bash", str(SCRIPT), check=False)


@pytest.fixture
def repo(tmp_path: Path) -> GitRepository:
    return GitRepository(tmp_path)


@pytest.mark.parametrize("path", DATA_FILES)
def test_data_file_is_rejected(repo: GitRepository, path: str) -> None:
    repo.commit(path)

    result = repo.check_data_files()

    assert result.returncode == 1
    assert path in result.stderr.splitlines()


@pytest.mark.parametrize("path", [*OTHER_FILES, "tests/fixtures/power.csv", "tests/fixtures/import/app.sqlite3"])
def test_other_file_is_accepted(repo: GitRepository, path: str) -> None:
    repo.commit(path)

    assert repo.check_data_files().returncode == 0


def test_data_file_deleted_in_later_commit_is_rejected(repo: GitRepository) -> None:
    repo.commit("power.csv")
    repo.remove("power.csv")

    assert repo.check_data_files().returncode == 1


def test_data_file_deleted_before_merge_is_rejected(repo: GitRepository) -> None:
    repo.git("switch", "--quiet", "--create", "feature")
    repo.commit("power.csv")
    repo.remove("power.csv")
    repo.git("switch", "--quiet", "main")
    repo.git("merge", "--quiet", "--no-ff", "--message", "merge", "feature")

    assert repo.check_data_files().returncode == 1


def test_data_file_added_in_merge_commit_is_rejected(repo: GitRepository) -> None:
    repo.git("switch", "--quiet", "--create", "feature")
    repo.commit("feature.txt")
    repo.git("switch", "--quiet", "main")
    repo.git("merge", "--quiet", "--no-ff", "--no-commit", "feature")
    repo.write("power.csv")
    repo.git("commit", "--quiet", "--message", "merge")

    assert repo.check_data_files().returncode == 1


def test_fixture_moved_out_of_fixtures_is_rejected(repo: GitRepository) -> None:
    repo.commit("tests/fixtures/power.csv")
    repo.git("mv", "tests/fixtures/power.csv", "power.csv")
    repo.git("commit", "--quiet", "--message", "move")

    assert repo.check_data_files().returncode == 1


def test_check_works_from_subdirectory(repo: GitRepository) -> None:
    repo.commit("power.csv")
    subdirectory = repo.root / "docs"
    subdirectory.mkdir()
    repo.root = subdirectory

    assert repo.check_data_files().returncode == 1


def test_check_fails_when_history_cannot_be_read(repo: GitRepository) -> None:
    repo.git("update-ref", "-d", "HEAD")

    assert repo.check_data_files().returncode != 0


@pytest.mark.parametrize("path", DATA_FILES)
def test_data_file_is_ignored_by_git(repo: GitRepository, path: str) -> None:
    shutil.copy(REPOSITORY_ROOT / ".gitignore", repo.root)

    assert repo.git("check-ignore", "--no-index", "--", path, check=False).returncode == 0


@pytest.mark.parametrize("path", OTHER_FILES)
def test_other_file_is_not_ignored_by_git(repo: GitRepository, path: str) -> None:
    shutil.copy(REPOSITORY_ROOT / ".gitignore", repo.root)

    assert repo.git("check-ignore", "--no-index", "--", path, check=False).returncode == 1


@pytest.mark.parametrize(
    ("path", "ignored"), [("tests/fixtures/import/power.csv", False), ("tests/fixtures/.env", True)]
)
def test_only_csv_in_fixtures_can_be_added(repo: GitRepository, path: str, *, ignored: bool) -> None:
    shutil.copy(REPOSITORY_ROOT / ".gitignore", repo.root)

    returncode = repo.git("check-ignore", "--no-index", "--", path, check=False).returncode

    assert (returncode == 0) is ignored
