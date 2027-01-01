# Solar Energy Studio の起動（ルートの start.cmd から呼び出す）。Ctrl+C で止めると、このウィンドウも閉じる
#   -NoBrowser: ブラウザを開かない
#   -NoPause: 終わるときに、キー入力を待たない（自動の確認用）
param([switch]$NoBrowser, [switch]$NoPause)

$ErrorActionPreference = "Stop"
$exitCode = 1

try {
    . (Join-Path $PSScriptRoot "common.ps1")
    $projectRoot = Enter-ProjectRoot
    $python = Join-Path $projectRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python)) { throw "まだセットアップしていません。先に setup.cmd を実行してください" }

    Write-Host "Solar Energy Studio を起動しています..."
    $options = @(if (-not $NoBrowser) { "--open-browser" })
    # 出力をパイプに通さない。通すと、Ctrl+C で PowerShell がアプリを強制終了し、途中の保存が失われる
    & $python -m solar_energy_studio @options
    $exitCode = $LASTEXITCODE
    # 原因は、アプリが先に表示している
    if ($exitCode -ne 0) { throw "アプリが終了しました（終了コード $exitCode）。上の表示を確かめてください" }
} catch {
    Write-Host ""
    Write-Host "エラー: $($_.Exception.Message)" -ForegroundColor Red
}

if (-not $NoPause) {
    Write-Host ""
    Read-Host "Enter キーを押すと、このウィンドウを閉じます" | Out-Null
}

exit $exitCode
