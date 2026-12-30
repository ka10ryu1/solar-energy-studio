# solar-energy-studio
株価チャート風のインタラクティブなグラフを備えた、太陽光発電・電力消費の可視化・分析ダッシュボード。

開発中です。目指す機能とロードマップは [docs/requirements.md](docs/requirements.md)、開発の規約は [AGENTS.md](AGENTS.md) を参照してください。

## 開発環境のセットアップ

[uv](https://docs.astral.sh/uv/getting-started/installation/) を使います。Python 3.14 は、なければ uv が `.python-version` に従って自動で用意します。

```bash
git clone https://github.com/ka10ryu1/solar-energy-studio.git
cd solar-energy-studio
uv sync --locked
```

設定を変更する場合は、`.env.example` を `.env` にコピーして編集します（任意）。設定できる項目は `.env.example` を参照してください。

## 検証

| 用途 | コマンド |
|---|---|
| フォーマット | `uv run ruff format .`（確認だけなら `uv run ruff format --check .`） |
| リント | `uv run ruff check .` |
| 型検査 | `uv run mypy` と `uv run ty check`（両方を通す） |
| テスト（カバレッジ 90% 未満で失敗） | `uv run pytest` |

PR を作成すると、GitHub Actions（`lint-and-test`）で同じ検証が実行されます。認証情報・実データの混入と、依存関係の脆弱性の検査については [docs/security.md](docs/security.md) を参照してください。
