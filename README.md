# solar-energy-studio
株価チャート風のインタラクティブなグラフを備えた、太陽光発電・電力消費の可視化・分析ダッシュボード。

開発中です。今は、架空のデータだけを表示します。目指す機能とロードマップは [docs/requirements.md](docs/requirements.md)、開発の規約は [AGENTS.md](AGENTS.md) を参照してください。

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
- チャートは、ホイールで拡大・縮小、ドラッグで移動できます。「全体を表示」で元に戻ります
- 選んだ期間や表示する項目は、ブラウザに保存され、次に開いたときも同じ設定で表示します

変更の履歴は [docs/release-notes.md](docs/release-notes.md) を参照してください。

## 検証

| 用途 | コマンド |
|---|---|
| フォーマット | `uv run ruff format .`（確認だけなら `uv run ruff format --check .`） |
| リント | `uv run ruff check .` |
| 型検査 | `uv run mypy` と `uv run ty check`（両方を通す） |
| テスト（カバレッジ 90% 未満で失敗） | `uv run pytest` |

PR を作成すると、GitHub Actions（`lint-and-test`）で同じ検証が実行されます。認証情報・実データの混入と、依存関係の脆弱性の検査については [docs/security.md](docs/security.md) を参照してください。
