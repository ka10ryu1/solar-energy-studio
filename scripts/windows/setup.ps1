# Solar Energy Studio のセットアップ（ルートの setup.cmd から呼び出す）。初回と、アプリを更新した後に実行する
# ログのファイルは作らない（ユーザー名を含むパスが残るのを避けるため）。終わった後にウィンドウを閉じないのは、setup.cmd が行う
$ErrorActionPreference = "Stop"

try {
    . (Join-Path $PSScriptRoot "common.ps1")
    . (Join-Path $PSScriptRoot "uv.ps1")
    Write-Host "=== Solar Energy Studio のセットアップ ===" -ForegroundColor Cyan
    Enter-ProjectRoot | Out-Null

    Initialize-Uv
    $uv = Find-Uv

    # 会社のネットワークなどでは、通信に必要な証明書が Windows にだけ登録されていることがある。検証は無効にしない。
    # uv 0.14 以降の Windows では、これが既定。0.11 より前の uv は、古い名前の UV_NATIVE_TLS だけを読む
    if (-not $env:UV_SYSTEM_CERTS) { $env:UV_SYSTEM_CERTS = "true" }
    if (-not $env:UV_NATIVE_TLS) { $env:UV_NATIVE_TLS = $env:UV_SYSTEM_CERTS }

    Write-Host "Python とライブラリを用意しています。初回は数分かかることがあります..."
    & $uv.Source sync --locked --no-dev
    if ($LASTEXITCODE -ne 0) {
        throw ("Python とライブラリを用意できませんでした（終了コード $LASTEXITCODE）。上の表示と、次のことを確かめてください`n" +
            "  - アプリを起動しているなら、止めてから実行する`n" +
            "  - インターネットにつながっているか`n" +
            "  - uv が古いなら、更新する（winget で入れた場合は winget upgrade --id astral-sh.uv）")
    }

    if (Test-Path -LiteralPath ".env") {
        Write-Host "設定ファイル（.env）は、今あるものを使います。"
    } else {
        Copy-Item -LiteralPath ".env.example" -Destination ".env"
        Write-Host "設定ファイル（.env）を作りました。"
    }

    Write-Host ""
    Write-Host "セットアップが終わりました。start.cmd をダブルクリックすると起動します。" -ForegroundColor Green
    exit 0
} catch {
    Write-Host ""
    Write-Host "エラー: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
