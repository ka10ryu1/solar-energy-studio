# チャート・GUI フレームワークの比較用の試作

Issue #5 の試作。同じ架空データ・同じ画面仕様で、次の 3 つを比べる。結果は [docs/technical-validation.md](../docs/technical-validation.md) を参照する。

| 試作 | ファイル |
|---|---|
| Streamlit + streamlit-echarts（非公式） | `app_streamlit_echarts.py` |
| Streamlit + Components v2 の自作部品 | `app_streamlit_v2.py`、`chart_component.js` |
| NiceGUI + `ui.echart` | `app_nicegui.py` |

- 製品のコードではない。#9 で本番の画面ができたら、この `poc/` を削除する
- 依存関係は `poc/pyproject.toml` と `poc/uv.lock` で固定し、本体には加えない
- 表示するのは `synthetic.py` が作る架空データだけで、ファイルには保存しない

## 準備

```bash
cd poc
uv sync --locked
uv run python fetch_echarts.py   # Components v2 の自作部品が使う ECharts を static/ に取得する
```

証明書のエラー（`UnknownIssuer`）でパッケージを取得できないときは、環境変数 `UV_SYSTEM_CERTS=true` を設定してやり直す。セキュリティ製品などが通信を検査している環境で起こり、OS に登録された証明書を使うと解決することがある。証明書の検証は無効にしない。

## 起動

どれも `poc/` で実行する。起動した PC からだけ開ける。

```bash
uv run streamlit run app_streamlit_echarts.py --server.port 8501   # http://127.0.0.1:8501
uv run streamlit run app_streamlit_v2.py --server.port 8503        # http://127.0.0.1:8503
uv run python app_nicegui.py --port 8502                           # http://127.0.0.1:8502
```

URL の後ろに条件を付けると、最初の表示を変えられる。例：`/?dataset=h10&unit=元データ&period=全期間&reduction=large`

| 名前 | 値 |
|---|---|
| `dataset` | `h3`（1 時間値 3 年分、既定）、`h10`（1 時間値 10 年分）、`m10`（30 分値 10 年分） |
| `unit` | `元データ`、`日`（既定）、`週`、`月`、`年` |
| `period` | `1日`、`1週`、`1か月`（既定）、`3か月`、`6か月`、`1年`、`全期間` |
| `average` | `7日平均`（既定）、`30日平均`、`90日平均`、`なし` |
| `reduction` | `none`（既定）、`lttb`（全系列を ECharts で間引く）、`large`（棒を大量データ用の描画にし、線を間引く） |

## 自動の検証と測定

Chromium（ヘッドレス）を使う。必要なシステムのライブラリがない場合は、`uv run playwright install-deps chromium`（sudo が必要）で入れる。

```bash
uv run playwright install --only-shell chromium
uv run python verify.py                                  # 必須検証項目（PC と iPhone 相当の画面）
uv run python verify_reconnect.py nicegui 10             # 通信が 10 秒切れて戻ったときの動作
uv run python bench.py --app nicegui --dataset h3        # 描画時間・応答・メモリ
```

測定は、ほかの重い処理と同時に実行しない。結果とスクリーンショットは、リポジトリに保存しない。

## iPhone 実機での確認

確認するのは架空データの画面だけだが、試作には認証がない。自宅など信頼できるネットワークで行い、終わったら必ず止める。

### 1. PC で起動する

Windows で直接動かす方法を勧める。ネットワークの追加設定が、ファイアウォールの許可だけで済む。

**Windows で動かす場合**（PowerShell。WSL とは別の場所にリポジトリを clone し、「準備」を行っておく）

```powershell
cd poc
uv run python app_nicegui.py --host 0.0.0.0 --port 8502
uv run streamlit run app_streamlit_v2.py --server.address 0.0.0.0 --server.port 8503
```

2 つは別々のウィンドウで実行する。先に、Windows の設定で Wi-Fi の種類が「プライベート ネットワーク」になっていることを確かめる。ファイアウォールの確認が出たら「プライベート ネットワーク」だけを許可する。この許可は、試作を止めても残るため、終わったら「4. 止める」で外す。

**WSL2 で動かす場合**

WSL2 の既定（NAT）では、WSL2 の中で `0.0.0.0` を指定しても、iPhone からは届かない。上と同じ起動の後、管理者の PowerShell で、Windows から WSL2 への転送とファイアウォールの許可を加える。

**加えた設定は、試作や PC を止めても自動では消えない**。ファイアウォールの規則は、既定で PC に保存される。転送の設定も、消すまで残るものとして扱う。確認が終わったら、必ず「4. 止める」で消す。

```powershell
$wsl = (wsl hostname -I).Trim().Split(" ")[0]
foreach ($port in 8502, 8503) {
  netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=$port connectaddress=$wsl connectport=$port
}
New-NetFirewallRule -DisplayName "ses-poc" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8502,8503 -Profile Private -RemoteAddress LocalSubnet
```

`-RemoteAddress LocalSubnet` で、同じサブネットの端末からの接続だけに絞る。`-Profile Private` は、Windows でネットワークの種類が「プライベート」のときだけ有効になる。

WSL2 をミラーモード（`.wslconfig` の `networkingMode=mirrored`）にしている場合は、転送は不要で、代わりに Hyper-V ファイアウォールの許可が要る。送信元は `LocalSubnet` のような名前では指定できないとみられる（資料にない）ため、自宅のネットワークの範囲を書く。`192.0.2.0/24` は書き方の例で、`ipconfig` の IPv4 アドレスとサブネット マスクに合わせて置き換える。

```powershell
New-NetFirewallHyperVRule -Name "ses-poc" -DisplayName "ses-poc" -Direction Inbound -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Protocol TCP -LocalPorts 8502,8503 -RemoteAddresses 192.0.2.0/24 -Profiles Private
```

Windows で動かす手順は、個人の PC と iPhone で確かめた。**WSL2 の手順は、まだ実行して確かめていない**。WSL2 の手順の根拠は次の資料で、2 つのポートを `foreach` でまとめる書き方と、全体の組み合わせは、資料にそのままの例がない。

| 内容 | 資料 |
|---|---|
| WSL2 への転送、WSL2 のアドレスの調べ方、ミラーモード | [WSL でのネットワーク アプリケーションへのアクセス](https://learn.microsoft.com/ja-jp/windows/wsl/networking) |
| 転送の追加・削除・一覧 | [netsh interface portproxy](https://learn.microsoft.com/en-us/windows-server/networking/technologies/netsh/netsh-interface-portproxy)（再起動後も残るかは書かれていない） |
| ファイアウォールの規則の追加・削除、`LocalSubnet`、既定の保存先 | [New-NetFirewallRule](https://learn.microsoft.com/en-us/powershell/module/netsecurity/new-netfirewallrule)、[Remove-NetFirewallRule](https://learn.microsoft.com/en-us/powershell/module/netsecurity/remove-netfirewallrule) |
| Hyper-V の規則の追加・削除・一覧 | [New-NetFirewallHyperVRule](https://learn.microsoft.com/en-us/powershell/module/netsecurity/new-netfirewallhypervrule)、[Remove-NetFirewallHyperVRule](https://learn.microsoft.com/en-us/powershell/module/netsecurity/remove-netfirewallhypervrule)、[Hyper-V ファイアウォール](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/hyper-v-firewall) |

### 2. iPhone で開く

1. iPhone を PC と同じ Wi-Fi につなぐ（ゲスト用の Wi-Fi は、端末どうしの通信が禁止されていることが多い）
2. PC の IP アドレスを、PowerShell の `ipconfig` で調べる（Wi-Fi またはイーサネットの IPv4 アドレス。WSL の `vEthernet` ではない）
3. Safari で `http://<PC の IP アドレス>:8502/`（NiceGUI）と `:8503/`（Streamlit）を開く。開けないときは、同じ PC のブラウザで `http://127.0.0.1:8502/` が開けるかを先に確かめる

IP アドレスや、家庭のネットワークの情報が写った画面は、Issue や PR に貼らない。

### 3. 確認する項目

NiceGUI と Streamlit のそれぞれで、縦向きで確かめる。`可 / 気になる / 不可` と、気付いたことを記録する。

| # | 操作 | 期待する動作 |
|---|---|---|
| 1 | 画面を開く | 文字やボタンがはみ出さず、チャートが読める |
| 2 | チャートを 1 本指で左右に動かす | 指に付いて滑らかに動く。ブラウザの「戻る」が起きない |
| 3 | チャートを 2 本指で広げる・縮める | チャートだけが拡大・縮小し、ページ全体は拡大されない |
| 4 | チャートの上から、上下にスワイプする | ページがスクロールする |
| 5 | チャートを軽く触る | 縦の線と、発電・消費・売買電・充放電の値が出る。指で隠れず読める |
| 6 | 下の細いスライダーの両端をつまむ | 狙った範囲に合わせられる |
| 7 | 拡大した後、系列・移動平均・集計単位を変える | 見ていた範囲が変わらない |
| 8 | 期間を「1年」「全期間」などに変える | 1 秒程度で切り替わる |
| 9 | 拡大した後、別のアプリに切り替え、30 秒と 5 分たってから戻る | 見ていた範囲が残り、続けて操作できる |
| 10 | iPhone の外観モードを変える（NiceGUI は画面の「ダーク」を押す） | 画面とチャートの両方の色が変わる |
| 11 | `/?dataset=h10&unit=元データ&period=全期間&reduction=large` を開き、2 と 3 を行う | どの程度引っかかるか |
| 12 | 横向きにする | チャートの幅が画面に合う |

9 の NiceGUI は、切断から 600 秒まで画面の状態を保つ設定で起動する。Streamlit は、既定の 120 秒を過ぎると、戻った後に集計単位などを変えたときに範囲が戻る見込み。

### 4. 止める

1. 起動したウィンドウで `Ctrl+C` を押す
2. WSL2 で動かした場合は、管理者の PowerShell で、加えた設定を消す（加えたものだけでよい）

   ```powershell
   foreach ($port in 8502, 8503) { netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=$port }
   Remove-NetFirewallRule -DisplayName "ses-poc"
   Remove-NetFirewallHyperVRule -Name "ses-poc"
   ```

3. 消えたことを確かめる。1 行目の結果に 8502 と 8503 がなく、2 行目が「見つからない」という趣旨のエラーになり、3 行目の結果に `ses-poc` がなければよい

   ```powershell
   netsh interface portproxy show all
   Get-NetFirewallRule -DisplayName "ses-poc"
   Get-NetFirewallHyperVRule -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
   ```

4. Windows で動かし、ファイアウォールの確認で許可した場合は、「Windows セキュリティ」の「ファイアウォールによるアプリケーションの許可」で、Python の許可を外す
5. iPhone でもう一度開き、つながらないことを確かめる
