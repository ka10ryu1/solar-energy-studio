"""アプリ全体で共有する設定を、環境変数と .env から読み込む。"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from ipaddress import IPv4Address, IPv4Network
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

LAN_ENV = "SES_LAN"
LAN_ADDRESS_ENV = "SES_LAN_ADDRESS"
# LAN のアドレスとして認める範囲（RFC 1918）。これ以外では待ち受けず、インターネットから直接届くアドレスで公開しない
LAN_NETWORKS = (IPv4Network("10.0.0.0/8"), IPv4Network("172.16.0.0/12"), IPv4Network("192.168.0.0/16"))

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
        is_lan_enabled: 同じ LAN のほかの端末からの接続を受け付けるか。
        lan_address: LAN での、この PC のアドレス。指定がなければ None。
    """

    data_dir: Path
    port: int = DEFAULT_PORT
    is_lan_enabled: bool = False
    lan_address: str | None = None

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
    raw_data_dir = env.get(DATA_DIR_ENV, "").strip()
    return AppConfig(
        # .env の値はシェルを通らず「~」が展開されないため、ここで展開する。
        # 相対パスはプロジェクト直下からのパスとして扱う（絶対パスなら PROJECT_ROOT は無視される）
        data_dir=PROJECT_ROOT / Path(raw_data_dir).expanduser() if raw_data_dir else DEFAULT_DATA_DIR,
        port=_parse_port(env.get(PORT_ENV, "").strip()),
        is_lan_enabled=_parse_lan(env.get(LAN_ENV, "").strip()),
        lan_address=_parse_lan_address(env.get(LAN_ADDRESS_ENV, "").strip()),
    )


def is_lan_address(address: IPv4Address) -> bool:
    """家庭などの LAN で使うアドレスかを返す。"""
    return any(address in network for network in LAN_NETWORKS)


def _parse_port(text: str) -> int:
    if not text:
        return DEFAULT_PORT

    # int は、全角の数字や「8_080」も受け付けてしまう
    if not (re.fullmatch(r"[0-9]{1,5}", text) and MIN_PORT <= int(text) <= MAX_PORT):
        raise ConfigError(f"{PORT_ENV} には、{MIN_PORT} から {MAX_PORT} までの整数を、半角の数字で指定してください")

    return int(text)


def _parse_lan(text: str) -> bool:
    # 「true」などを推測で有効と扱うと、意図しない公開につながる
    if text not in {"", "0", "1"}:
        raise ConfigError(f"{LAN_ENV} には、LAN に公開するなら 1 を、しないなら 0 を、半角の数字で指定してください")

    return text == "1"


def _parse_lan_address(text: str) -> str | None:
    if not text:
        return None

    try:
        address = IPv4Address(text)
    except ValueError:
        # 元の例外には、設定された値が含まれるため、つなげない
        address = None

    if address is None or not is_lan_address(address):
        raise ConfigError(
            f"{LAN_ADDRESS_ENV} には、LAN でのこの PC のアドレスを、192.168.0.10 のような形で指定してください。"
            "使えるのは、10、172.16 から 172.31、192.168 のどれかで始まる IPv4 アドレスだけです"
        )

    return str(address)
