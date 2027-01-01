# solar-energy-studio
株価チャート風のインタラクティブなグラフを備えた、太陽光発電・電力消費の可視化・分析ダッシュボード。

開発中です。架空のデータの表示と、標準形式の CSV の取り込み・書き出しができます。メーカーのアプリの CSV には、まだ対応していません（[#16](https://github.com/ka10ryu1/solar-energy-studio/issues/16)）。目指す機能とロードマップは [docs/requirements.md](docs/requirements.md)、開発の規約は [AGENTS.md](AGENTS.md) を参照してください。

## 開発環境のセットアップ

[uv](https://docs.astral.sh/uv/getting-started/installation/) を使います。Python 3.14 は、なければ uv が `.python-version` に従って自動で用意します。

```bash
git clone https://github.com/ka10ryu1/solar-energy-studio.git
cd solar-energy-studio
uv sync --locked
```

設定を変更する場合は、`.env.example` を `.env` にコピーして編集します（任意）。設定できる項目は `.env.example` を参照してください。

## 起動

```bash
uv run python -m solar_energy_studio
```

起動した PC のブラウザで <http://127.0.0.1:8080/> を開きます。止めるときは、起動したウィンドウで `Ctrl+C` を押します。

- 初めて起動したときに、前日までの 3 年分の架空データを作り、データの保存先（既定では `data/`）の DB に保存します。以後の起動では、同じデータを使います
- 画面は、起動した PC からだけ開けます。スマートフォンなど、ほかの端末からの利用にはまだ対応していません
- 開けるアドレスは、<http://127.0.0.1:8080/> と <http://localhost:8080/> だけです。ほかの名前やポートで開いた場合と、別の Web サイトからの接続は断ります。防げる範囲と残るリスクは、[docs/architecture.md](docs/architecture.md#別の-web-サイトからの接続対策) を参照してください
- チャートは、ホイールで拡大・縮小、ドラッグで移動できます。「全体を表示」で元に戻ります
- 選んだ期間や表示する項目は、ブラウザに保存され、次に開いたときも同じ設定で表示します

### CSV の取り込みと書き出し

- **取り込み**：画面の上の「取り込み」で、このアプリで書き出した「計測値」の CSV か、[同じ形式](docs/architecture.md#標準の-csv-形式)の CSV を選びます。内容と、値が変わる件数を確かめてから取り込みます。誤りのある行が 1 つでもあれば、行番号と理由を示し、何も取り込みません
- **書き出し**：画面の上の「書き出し」で選びます
  - 計測値：区間ごとの全期間の値。取り込み直せます
  - 集計結果：画面で選んだ期間と集計単位ごとの合計。取り込み直せません
- 架空のサンプル [tests/fixtures/sample.csv](tests/fixtures/sample.csv) で試せます。取り込むと、架空データに 2030 年 1 月の 1 週間分が加わります。取り込みは取り消せないため、最初の状態に戻すには、アプリを止めて、データの保存先の DB（`solar-energy.sqlite3`）を消します。取り込んだデータは、すべて消えます
- 書き出したファイルを、このリポジトリの中に置かないでください

変更の履歴は [docs/release-notes.md](docs/release-notes.md) を参照してください。

## 検証

| 用途 | コマンド |
|---|---|
| フォーマット | `uv run ruff format .`（確認だけなら `uv run ruff format --check .`） |
| リント | `uv run ruff check .` |
| 型検査 | `uv run mypy` と `uv run ty check`（両方を通す） |
| テスト（カバレッジ 90% 未満で失敗） | `uv run pytest` |

PR を作成すると、GitHub Actions（`lint-and-test`）で同じ検証が実行されます。認証情報・実データの混入と、依存関係の脆弱性の検査については [docs/security.md](docs/security.md) を参照してください。
