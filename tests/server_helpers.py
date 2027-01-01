"""アプリのサーバーを、別のプロセスで実際に起動するテストで共有する準備。"""

import os
import socket


def free_port() -> int:
    """今は空いているポートの番号を返す。"""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def server_environment() -> dict[str, str]:
    """起動するプロセスに渡す環境変数を返す。"""
    # pytest の中だと分かると、NiceGUI がテスト用の動作に変わる
    env = {name: value for name, value in os.environ.items() if not name.startswith(("PYTEST", "NICEGUI"))}
    return env | {"PYTHONIOENCODING": "utf-8"}
