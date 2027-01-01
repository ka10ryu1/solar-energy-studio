# uv を探し、なければ winget でインストールする処理。setup.ps1 から読み込む。Windows PowerShell 5.1 で動かす

function Get-RegisteredPath {
    # Windows に登録された PATH を返す。開いたままのウィンドウの PATH には、後から登録された分が入っていない
    foreach ($scope in "Machine", "User") { [Environment]::GetEnvironmentVariable("Path", $scope) }
}

function Find-Uv {
    $uv = Get-Command "uv" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $uv) {
        $env:Path = (@($env:Path) + (Get-RegisteredPath)) -join ";"
        $uv = Get-Command "uv" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    }

    return $uv
}

function Initialize-Uv {
    # uv を使えるようにする。winget の進み具合がそのまま表示されるよう、この関数の出力を変数やパイプで受け取らない
    if (Find-Uv) { return }

    $answer = Read-Host "Python とライブラリの管理に使う uv が見つかりません。winget でインストールしますか？ [Y/n]"
    if ($answer -notmatch "^\s*(y|yes)?\s*$") {
        throw "セットアップには uv が必要です。https://docs.astral.sh/uv/ の手順でインストールしてから、もう一度実行してください"
    }

    $winget = Get-Command "winget" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $winget) {
        throw ("winget が見つかりません。Microsoft Store で「アプリ インストーラー」を更新するか、" +
            "https://docs.astral.sh/uv/ の手順で uv をインストールしてから、もう一度実行してください")
    }

    & $winget.Source install --id astral-sh.uv --exact --source winget
    $exitCode = $LASTEXITCODE
    # winget は、インストール済みで更新もない場合などに 0 以外を返す。終了コードではなく、uv が見つかるかで判断する
    if (-not (Find-Uv)) {
        throw ("uv をインストールできなかったか、インストールした uv が見つかりません（winget の終了コード $exitCode）。" +
            "上の表示を確かめて、もう一度 setup.cmd を実行してください")
    }
}
