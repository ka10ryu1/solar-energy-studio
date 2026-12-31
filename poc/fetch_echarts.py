"""Components v2 の自作部品が使う ECharts 本体を、npm から取得して static/ に置く。"""

import base64
import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

VERSION = "6.1.0"
# npm のレジストリが公開している integrity の値
SHA512 = "q0yaFPggC9FUdsWH4blavRWFmxdrIodbkoKNAjJudAI6CA9gNPxHtV2RcZNEepZVlk4yvBYkOkbk6HIVpIyHZA=="
URL = f"https://registry.npmjs.org/echarts/-/echarts-{VERSION}.tgz"
TARGET = Path(__file__).parent / "static" / "echarts.js"


def main() -> None:
    """配布物を検証し、ES モジュール版の 1 ファイルだけを取り出す。"""
    with urllib.request.urlopen(URL, timeout=60) as response:
        archive = response.read()

    if base64.b64encode(hashlib.sha512(archive).digest()).decode() != SHA512:
        raise ValueError(f"checksum mismatch: url={URL}")

    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        member = tar.extractfile("package/dist/echarts.esm.min.mjs")
        if member is None:
            raise ValueError(f"file not found in archive: url={URL}")

        TARGET.parent.mkdir(exist_ok=True)
        TARGET.write_bytes(member.read())


if __name__ == "__main__":
    main()
