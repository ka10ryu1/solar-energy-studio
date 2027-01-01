# setup.ps1 と start.ps1 で共有する処理。Windows PowerShell 5.1 で動かす

function Enter-ProjectRoot {
    # プロジェクトのフォルダに移動し、そのパスを返す。WSL の中かネットワーク上（UNC パス）にあれば、理由を示して断る
    $root = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
    if ($root.StartsWith("\\")) {
        throw ("このフォルダは、WSL の中か、ネットワーク上にあります。DB を安全に使えないうえ、WSL 用の Python の環境（.venv）を" +
            "壊すおそれもあるため、ここからは使えません。Windows のローカルディスク（C ドライブなど）に取得し直して、そこで実行してください")
    }

    Set-Location -LiteralPath $root
    return $root
}
