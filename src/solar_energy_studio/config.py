"""アプリ全体で共有する設定を、環境変数と .env から読み込む。"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

# リポジトリのルート（src/solar_energy_studio/config.py から 2 階層上）。
# 起動時のカレントフォルダに依存しないよう、.env とデータの保存先の基準にする
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATA_DIR_ENV = "SES_DATA_DIR"
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
# 更新前の写しも同じ拡張子で作る。変えるときは .gitignore と scripts/check-data-files.sh の対象に入る名前にする
DATABASE_FILENAME = "solar-energy.sqlite3"
ENV_FILENAME = ".env"

PORT_ENV = "SES_PORT"
DEFAULT_PORT = 8080
# 1023 以下は、ほかのサービスに割り当てられた番号で、Linux では管理者でないと使えない
MIN_PORT, MAX_PORT = 1024, 65535

# 平均と期間の比較に必要な充足率（値がある区間の割合）。これより低ければ算出不能とする。
# 根拠のある値ではなく、仮に決めたもの
MIN_COVERAGE = 0.9

# 充放電の推計で、区間ごとの正味がこの範囲（±、ちょうどを含む）なら 0 とみなす。4 項目がそれぞれ
# 0.01 kWh 単位に四捨五入されているとき、丸めだけで出うる最大の誤差（5 Wh × 4 項目）
NET_CHARGE_TOLERANCE_WH = 20

# 任意期間と、取り込む計測値の日付の範囲。日付の計算で扱える範囲を超えず、どの長さでも月ごとの表示を選べるようにする
FIRST_DATE, LAST_DATE = date(2000, 1, 1), date(2099, 12, 31)

# 取り込むファイルの大きさの上限。30 分値 10 年分の標準形式（約 10 MB）が、余裕を持って入る
MAX_IMPORT_MEGABYTES = 20
MAX_IMPORT_BYTES = MAX_IMPORT_MEGABYTES * 1024 * 1024


class ConfigError(ValueError):
    """設定の値を使えない。メッセージは利用者向けで、設定された値やパスを含めない。"""


@dataclass(frozen=True)
class AppConfig:
    """起動時に環境変数から決まる設定。

    Attributes:
        data_dir: アプリのデータを保存するディレクトリ（絶対パス）。
        port: 画面のサーバーが待ち受けるポート番号。
    """

    data_dir: Path
    port: int = DEFAULT_PORT

    @property
    def database_path(self) -> Path:
        """SQLite の DB のパス。"""
        return self.data_dir / DATABASE_FILENAME


def load_env_file(path: Path | None = None) -> None:
    """.env の値を環境変数に読み込む。既に設定されている環境変数は上書きしない。

    ファイルがない場合は何もしない。

    Args:
        path: 読み込む .env のパス。省略時はプロジェクト直下の .env。

    Raises:
        ConfigError: 文字コードが UTF-8 でない場合。
    """
    try:
        load_dotenv(path or PROJECT_ROOT / ENV_FILENAME, override=False)
    except UnicodeDecodeError:
        # 元の例外には、ファイルの内容が含まれるため、つなげない
        raise ConfigError(".env を読めません。文字コードを UTF-8 にして保存し直してください") from None


def load_app_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    """環境変数から設定を読み込む。ディレクトリの作成は行わない。

    .env の値も使う場合は、先に `load_env_file` を呼び出す。

    Args:
        environ: 参照する環境変数。省略時は `os.environ`。

    Returns:
        読み込んだ設定。

    Raises:
        ConfigError: 値が正しくない場合。
    """
    env = os.environ if environ is None else environ
    port = _parse_port(env.get(PORT_ENV, "").strip())
    raw_data_dir = env.get(DATA_DIR_ENV, "").strip()
    if not raw_data_dir:
        return AppConfig(data_dir=DEFAULT_DATA_DIR, port=port)

    # .env の値はシェルを通らず「~」が展開されないため、ここで展開する。
    # 相対パスはプロジェクト直下からのパスとして扱う（絶対パスなら PROJECT_ROOT は無視される）
    return AppConfig(data_dir=PROJECT_ROOT / Path(raw_data_dir).expanduser(), port=port)


def _parse_port(text: str) -> int:
    if not text:
        return DEFAULT_PORT

    # int は、全角の数字や「8_080」も受け付けてしまう
    if not (re.fullmatch(r"[0-9]{1,5}", text) and MIN_PORT <= int(text) <= MAX_PORT):
        raise ConfigError(f"{PORT_ENV} には、{MIN_PORT} から {MAX_PORT} までの整数を、半角の数字で指定してください")

    return int(text)
