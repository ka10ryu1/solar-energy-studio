#!/usr/bin/env bash
# CSV や DB など、家庭の電力の実データを含みうるファイルが Git の履歴にないかを検査する。
#
# Gitleaks は認証情報の検査で、CSV の計測値は検知できず、バイナリの DB は読み飛ばすため、ファイル名で検査する。
# 後のコミットで削除しても履歴から取り出せるので、最新の状態だけでなく HEAD の履歴全体を調べる。
#
# 対象を変えるときは、.gitignore の「アプリのデータ」の節と docs/security.md も合わせて直す。
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

pathspecs=(
  # アプリの既定のデータ保存先
  ':(icase)data'
  # Windows で作ったファイルは拡張子が大文字のことがあるため、大文字・小文字を区別しない
  ':(icase)*.csv' ':(icase)*.xls' ':(icase)*.xlsx'
  ':(icase)*.db' ':(icase)*.db3' ':(icase)*.sqlite' ':(icase)*.sqlite3'
  # SQLite の WAL・ジャーナル（app.db-wal など）と、複製・圧縮したファイル（app.db.bak、power.csv.gz など）。
  # 拡張子の後に英数字以外が続く名前をまとめて対象にする（.dbml などの別の拡張子は含めない）
  ':(icase)*.csv[!0-9A-Za-z]*' ':(icase)*.xls[!0-9A-Za-z]*' ':(icase)*.xlsx[!0-9A-Za-z]*'
  ':(icase)*.db[!0-9A-Za-z]*' ':(icase)*.db3[!0-9A-Za-z]*'
  ':(icase)*.sqlite[!0-9A-Za-z]*' ':(icase)*.sqlite3[!0-9A-Za-z]*'
  # 架空のテストデータの置き場所だけを例外にする
  ':(exclude)tests/fixtures'
)

# 既定の動作では、マージ前に削除したファイル（--full-history）と、マージコミットで加えたファイル（--diff-merges）を見落とす。
# 後者だけでも両方を検知できることを確認したが、暗黙の動作に頼らないよう両方を指定する
found=$(
  git -c core.quotePath=false log --full-history --diff-merges=first-parent --diff-filter=d --name-only \
    --format='commit %h' HEAD -- "${pathspecs[@]}"
)

if [[ -n $found ]]; then
  echo "実データの可能性があるファイルが Git の履歴にあります（対応手順: docs/security.md）" >&2
  echo "$found" >&2
  exit 1
fi

echo "実データの可能性があるファイルはありません"
