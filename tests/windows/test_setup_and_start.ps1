# setup.cmd と start.cmd の確認。利用者と同じ Windows PowerShell 5.1 で動かす。CI の windows ジョブと、手元の Windows で使う
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tests\windows\test_setup_and_start.ps1
# .env がない、取得したばかりのフォルダで実行する。uv が必要。ブラウザは開かない
#   -Port: 空いているポートの番号
#   -UncRoot: このフォルダを UNC パスで表したもの。省略すると、管理者用の共有（\\localhost\C$ など）を使う
param([int]$Port = 8599, [string]$UncRoot = "")

$ErrorActionPreference = "Stop"
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
Set-Location -LiteralPath $projectRoot
if (-not $UncRoot) { $UncRoot = "\\localhost\" + $projectRoot.Replace(":", "$") }
$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$url = "http://127.0.0.1:$Port/"
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("ses-test-" + [guid]::NewGuid().ToString("N"))
$stopLimitSeconds = 15
# 英語の Windows（CI など）でも、起動したスクリプトとアプリの日本語の表示を読み取れるようにする
$savedEncoding = [Console]::OutputEncoding
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8 = "1"
Add-Type -AssemblyName System.Net.Http

function Assert([bool]$condition, [string]$message) {
    if (-not $condition) { throw "確認に失敗しました: $message" }
}

function Step([string]$message) {
    Write-Host "--- $message" -ForegroundColor Cyan
}

# スクリプトを最後まで実行し、終了コードと表示を返す
function Invoke-Script([string]$path, [string[]]$options = @()) {
    # 子のプロセスのエラー出力で、このスクリプトを止めない
    $ErrorActionPreference = "Continue"
    $text = & $powershell -NoProfile -ExecutionPolicy Bypass -File $path @options 2>&1 | Out-String
    return @{ ExitCode = $LASTEXITCODE; Text = $text }
}

function Test-Running {
    try {
        $status = Invoke-WebRequest "${url}ses-status" -UseBasicParsing -TimeoutSec 5
        return $status.Content -eq '{"app":"solar-energy-studio"}'
    } catch {
        return $false
    }
}

# 別のウィンドウに Ctrl+C を送る。送る側も止まってしまうため、別のプロセスで無効にしてから送る
$sendCtrlC = @'
param([int]$TargetPid)
Add-Type -Namespace Win32 -Name Console -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern bool FreeConsole();
[DllImport("kernel32.dll")] public static extern bool AttachConsole(uint processId);
[DllImport("kernel32.dll")] public static extern bool SetConsoleCtrlHandler(System.IntPtr handler, bool add);
[DllImport("kernel32.dll")] public static extern bool GenerateConsoleCtrlEvent(uint ctrlEvent, uint processGroupId);
"@
[Win32.Console]::FreeConsole() | Out-Null
if (-not [Win32.Console]::AttachConsole($TargetPid)) { exit 2 }
[Win32.Console]::SetConsoleCtrlHandler([System.IntPtr]::Zero, $true) | Out-Null
if (-not [Win32.Console]::GenerateConsoleCtrlEvent(0, 0)) { exit 3 }
exit 0
'@

# Ctrl+C を無効にしてこのスクリプトが起動されていると、その設定が start.cmd にも引き継がれる。
# ダブルクリックしたときと同じ条件にするため、有効に戻す
Add-Type -Namespace Win32 -Name CtrlHandler -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern bool SetConsoleCtrlHandler(System.IntPtr handler, bool add);
"@
[Win32.CtrlHandler]::SetConsoleCtrlHandler([System.IntPtr]::Zero, $false) | Out-Null

New-Item -ItemType Directory -Path $work | Out-Null
$sender = Join-Path $work "send-ctrl-c.ps1"
Set-Content -LiteralPath $sender -Value $sendCtrlC -Encoding UTF8
$window = $null
$app = $null

try {
    Assert (-not (Test-Path -LiteralPath ".env")) ".env がすでにあります。取得したばかりのフォルダで実行してください"
    Assert (-not (Test-Running)) "ポート $Port で、すでにアプリが動いています"
    $startScript = Join-Path $projectRoot "scripts\windows\start.ps1"

    Step "セットアップの前の起動は、理由を示して断る"
    if (-not (Test-Path -LiteralPath $python)) {
        $result = Invoke-Script $startScript @("-NoPause", "-NoBrowser")
        Assert ($result.ExitCode -eq 1 -and $result.Text -match "先に setup\.cmd を実行してください") $result.Text
    }

    Step "WSL の中やネットワーク上のフォルダ（UNC パス）では、理由を示して断る"
    foreach ($name in "setup.ps1", "start.ps1") {
        $options = if ($name -eq "start.ps1") { @("-NoPause", "-NoBrowser") } else { @() }
        $result = Invoke-Script (Join-Path $UncRoot "scripts\windows\$name") $options
        Assert ($result.ExitCode -eq 1 -and $result.Text -match "WSL の中か、ネットワーク上にあります") $result.Text
    }

    Step "setup.cmd でセットアップする"
    # 「続行するには何かキーを押してください」で止まらないよう、入力を空にする
    cmd.exe /d /c "setup.cmd < nul"
    Assert ($LASTEXITCODE -eq 0) "setup.cmd が終了コード $LASTEXITCODE で終わりました"
    Assert (Test-Path -LiteralPath $python) "仮想環境の python.exe がありません"
    Assert (Test-Path -LiteralPath ".env") ".env が作られていません"

    Step "もう一度セットアップしても、.env を上書きしない"
    Set-Content -LiteralPath ".env" -Value "SES_PORT=$Port" -Encoding Ascii
    cmd.exe /d /c "setup.cmd < nul"
    Assert ($LASTEXITCODE -eq 0) "2 回目の setup.cmd が終了コード $LASTEXITCODE で終わりました"
    Assert ((Get-Content -LiteralPath ".env") -eq "SES_PORT=$Port") ".env が書き換わりました"

    # ポートは .env の SES_PORT で指定する。データは、この確認だけのフォルダに作る
    Remove-Item -LiteralPath "env:SES_PORT" -ErrorAction SilentlyContinue
    $env:SES_DATA_DIR = Join-Path $work "data"

    Step "別のアプリがポートを使っていれば、対処を示して断る"
    $other = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any, $Port)
    $other.Start()
    try {
        $result = Invoke-Script $startScript @("-NoPause", "-NoBrowser")
        Assert ($result.ExitCode -eq 1) "別のアプリがいても、終了コードが $($result.ExitCode) になりました"
        Assert ($result.Text -match "SES_PORT") $result.Text
    } finally {
        $other.Stop()
    }

    Step "start.cmd で起動する。バッチはすぐに終わり、別のウィンドウでアプリが動く"
    $cmd = Start-Process -PassThru -FilePath "cmd.exe" -ArgumentList "/d", "/c", "start.cmd -NoBrowser" -WorkingDirectory $projectRoot
    # バッチが残っていると、Ctrl+C で「バッチ ジョブを終了しますか (Y/N)?」と聞かれる
    Assert ($cmd.WaitForExit(30000)) "start.cmd が終わりません"
    # -NoPause を付けていないので、起動に失敗すると、キー入力を待って残る。最後に止められるよう、先に控える
    $started = Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($startScript) } | Select-Object -First 1
    Assert ($null -ne $started) "start.ps1 のウィンドウが見つかりません"
    $window = Get-Process -Id $started.ProcessId
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline -and -not (Test-Running)) { Start-Sleep -Milliseconds 500 }
    Assert (Test-Running) "アプリが応答しません"

    $listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen)
    Assert (-not ($listeners | Where-Object { $_.LocalAddress -ne "127.0.0.1" })) "127.0.0.1 以外でも待ち受けています"
    $app = Get-Process -Id $listeners[0].OwningProcess
    # 先にハンドルを開いておかないと、終わった後に終了コードを読めない
    $null = $app.Handle
    $page = Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 30
    Assert ($page.StatusCode -eq 200 -and $page.Content -match "<title>Solar Energy Studio</title>") "画面を開けません"

    Step "もう一度起動すると、起動中の画面のアドレスを示して正常に終わる"
    $result = Invoke-Script $startScript @("-NoPause", "-NoBrowser")
    Assert ($result.ExitCode -eq 0) "2 つ目の起動が、終了コード $($result.ExitCode) で終わりました"
    Assert ($result.Text -match [regex]::Escape($url)) $result.Text
    Assert (@(Get-NetTCPConnection -LocalPort $Port -State Listen).Count -eq 1) "2 つ目も待ち受けています"

    Step "画面を開いたまま（WebSocket とポーリング）、Ctrl+C で止める"
    $socketIo = "127.0.0.1:$Port/_nicegui_ws/socket.io/?EIO=4&transport="
    $webSocket = [System.Net.WebSockets.ClientWebSocket]::new()
    $webSocket.ConnectAsync([uri]"ws://${socketIo}websocket", [System.Threading.CancellationToken]::None).Wait()
    $http = [System.Net.Http.HttpClient]::new()
    $http.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
    $opened = $http.GetStringAsync("http://${socketIo}polling").Result
    $session = ($opened.Substring(1) | ConvertFrom-Json).sid
    $polling = $http.GetAsync("http://${socketIo}polling&sid=$session")
    Start-Sleep -Seconds 1
    Assert ($webSocket.State -eq "Open" -and -not $polling.IsCompleted) "画面との接続を保てていません"

    $stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
    & $powershell -NoProfile -ExecutionPolicy Bypass -File $sender -TargetPid $window.Id
    Assert ($LASTEXITCODE -eq 0) "Ctrl+C を送れませんでした（終了コード $LASTEXITCODE）"
    Assert ($app.WaitForExit($stopLimitSeconds * 1000)) "Ctrl+C の後、$stopLimitSeconds 秒たってもアプリが止まりません"
    Assert ($app.ExitCode -eq 0) "アプリが、終了コード $($app.ExitCode) で終わりました"
    # PowerShell に強制的に終わらされても、終了コードは 0 になる。後片付けをしていれば、待たせていた要求に応答が返る
    $answered = try { $polling.Wait(5000) } catch { $false }
    Assert $answered "アプリが、後片付けをせずに終わりました"
    # 確認や入力を待っていると、終わらない
    Assert ($window.WaitForExit($stopLimitSeconds * 1000)) "Ctrl+C の後、$stopLimitSeconds 秒たってもウィンドウが閉じません"
    Write-Host ("止まるまでの時間（Ctrl+C を送る準備を含む）: {0:N1} 秒" -f $stopwatch.Elapsed.TotalSeconds)
    Assert (-not (Test-Running)) "止めた後も応答しています"

    Write-Host "Windows でのセットアップと起動を確認しました。" -ForegroundColor Green
} finally {
    # 失敗したときに、起動したものを残さない
    foreach ($process in $app, $window) {
        if ($process -and -not $process.HasExited) { Stop-Process -Id $process.Id -Force }
    }

    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    [Console]::OutputEncoding = $savedEncoding
}
