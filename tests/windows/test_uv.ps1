# scripts\windows\uv.ps1 の確認。CI の windows ジョブと、手元の Windows で使う
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tests\windows\test_uv.ps1
# winget と uv は、一時フォルダに作った偽物を使う。本物の winget は実行せず、パソコンの設定も変えない
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\..\scripts\windows\uv.ps1")

$work = Join-Path ([System.IO.Path]::GetTempPath()) ("ses-test-" + [guid]::NewGuid().ToString("N"))
$savedPath = $env:Path
# 英語の Windows（CI など）でも、日本語の表示を読めるようにする
$savedEncoding = [Console]::OutputEncoding
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$system32 = Join-Path $env:SystemRoot "System32"

# 入力と、Windows に登録された PATH だけを差し替える
function Read-Host { $script:asked++; return $script:answer }
function Get-RegisteredPath { return $script:registered }

function Assert([bool]$condition, [string]$message) {
    if (-not $condition) { throw "確認に失敗しました: $message" }
}

# 偽の winget と uv を用意して Initialize-Uv を実行し、結果を返す
#   Winget: winget があるか。Code: winget の終了コード。Installs: winget が uv を置くか。Registered: 先に uv が登録されているか
function Invoke-Case([string]$answer, [bool]$winget, [int]$code, [bool]$installs, [bool]$registered) {
    $script:asked = 0
    $script:answer = $answer
    $root = Join-Path $work ([guid]::NewGuid().ToString("N"))
    $script:registered = Join-Path $root "登録 & 済み (1)"
    $bin = Join-Path $root "bin"
    New-Item -ItemType Directory -Path $script:registered, $bin | Out-Null
    $uv = Join-Path $script:registered "uv.cmd"
    if ($registered) { Set-Content -LiteralPath $uv -Value "@exit /b 0" -Encoding Ascii }
    if ($winget) {
        $lines = @("@echo off", "echo %*> `"%~dp0called.txt`"")
        if ($installs) { $lines += "echo @exit /b 0 > `"%FAKE_UV%`"" }
        Set-Content -LiteralPath (Join-Path $bin "winget.cmd") -Value ($lines + "exit /b $code") -Encoding Ascii
    }

    $env:FAKE_UV = $uv
    $env:Path = "$bin;$system32"
    $message = ""
    try { Initialize-Uv } catch { $message = $_.Exception.Message }
    $called = Join-Path $bin "called.txt"
    $found = Find-Uv
    return @{
        Message = $message
        Asked = $script:asked
        Called = if (Test-Path -LiteralPath $called) { (Get-Content -LiteralPath $called).Trim() } else { "" }
        Found = $null -ne $found -and $found.Source -eq $uv
    }
}

try {
    $case = Invoke-Case -answer "n" -winget $true -code 0 -installs $true -registered $false
    Assert ($case.Message -match "セットアップには uv が必要です" -and $case.Called -eq "") "断ったのに、続行しました: $($case.Message)"

    $case = Invoke-Case -answer "" -winget $false -code 0 -installs $false -registered $false
    Assert ($case.Message -match "winget が見つかりません") "winget がないことを示していません: $($case.Message)"

    # 前にインストールしたまま、古いウィンドウから実行した場合
    $case = Invoke-Case -answer "" -winget $true -code 0 -installs $false -registered $true
    Assert ($case.Message -eq "" -and $case.Found) "登録済みの uv を使えません: $($case.Message)"
    Assert ($case.Asked -eq 0 -and $case.Called -eq "") "uv があるのに、インストールしようとしました"

    foreach ($answer in "", "Y", "yes") {
        $case = Invoke-Case -answer $answer -winget $true -code 0 -installs $true -registered $false
        Assert ($case.Message -eq "" -and $case.Found -and $case.Asked -eq 1) "「$answer」でインストールできません: $($case.Message)"
        Assert ($case.Called -eq "install --id astral-sh.uv --exact --source winget") "winget の引数が違います: $($case.Called)"
    }

    # 0x8A15002B: 更新がない
    $case = Invoke-Case -answer "" -winget $true -code -1978335189 -installs $true -registered $false
    Assert ($case.Message -eq "" -and $case.Found) "uv があるのに、winget の終了コードだけで失敗にしました: $($case.Message)"

    foreach ($code in 1, 0) {
        $case = Invoke-Case -answer "" -winget $true -code $code -installs $false -registered $false
        Assert ($case.Message -match "終了コード $code）") "uv がないのに、失敗を示していません: $($case.Message)"
    }

    Write-Host "uv のインストールの処理を確認しました。" -ForegroundColor Green
} finally {
    $env:Path = $savedPath
    Remove-Item -LiteralPath "env:FAKE_UV" -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    [Console]::OutputEncoding = $savedEncoding
}
