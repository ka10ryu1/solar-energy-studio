"""ブロックの終了後（インデントが戻る箇所）に空行を挿入する整形ツール。

AGENTS.md の「インデントが戻る場所には空行を入れる」規約を機械的に適用する。
else / elif / except / finally / case など、同じ構文の続きを表すキーワードの前には入れない。

    uv run python tools/insert_block_blank_lines.py src tests tools
    uv run python tools/insert_block_blank_lines.py --check src tests tools
"""

import argparse
import io
import sys
import tokenize
from pathlib import Path

CONTINUATION_KEYWORDS = ("else", "elif", "except", "finally")


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _find_insertion_lines(lines: list[str]) -> set[int]:
    """直前に空行が必要な行の番号（0 始まり）を返す。"""
    insertion_lines: set[int] = set()
    comment_lines: set[int] = set()
    block_heads: list[str] = []  # 今いるブロックを開いた文の、先頭の語（外側から順）
    statement_head = ""
    at_statement_start = True
    dedented = False
    for token in tokenize.generate_tokens(iter(lines).__next__):
        index = token.start[0] - 1
        if token.type == tokenize.INDENT:
            block_heads.append(statement_head)
        elif token.type == tokenize.DEDENT:
            block_heads.pop()
            dedented = True
        elif token.type == tokenize.NEWLINE:
            at_statement_start = True
        elif token.type == tokenize.COMMENT:
            if not lines[index][: token.start[1]].strip():
                comment_lines.add(index)
        elif at_statement_start and token.type not in {tokenize.NL, tokenize.ENDMARKER}:
            at_statement_start = False
            statement_head = token.string
            # case は変数名や関数名にも使えるため、語ではなく位置で見分ける。match の直下に書けるのは case 節だけ
            is_case_clause = block_heads[-1:] == ["match"]
            if dedented and token.string not in CONTINUATION_KEYWORDS and not is_case_clause:
                insertion_lines.add(_first_line_with_comments(lines, comment_lines, index))

            dedented = False

    return {index for index in insertion_lines if lines[index - 1].strip()}


def _first_line_with_comments(lines: list[str], comment_lines: set[int], index: int) -> int:
    """文の直前に続く同じインデントのコメントを、その文の説明とみなし、まとまりの先頭の行の番号を返す。"""
    indent = _indent_of(lines[index])
    while index - 1 in comment_lines and _indent_of(lines[index - 1]) == indent:
        index -= 1

    return index


def insert_block_blank_lines(source: str) -> str:
    """ブロックの終了後の行の直前に空行を挿入したソースを返す。

    Args:
        source: Python のソースコード。

    Returns:
        整形後のソース。変更がなければ入力と同じ文字列。
    """
    # tokenize の行番号と合わせるため、\n だけで分ける。str.splitlines は U+2028 や改ページなどでも分けてしまう
    lines = list(io.StringIO(source))
    insertion_lines = _find_insertion_lines(lines)

    output: list[str] = []
    for index, line in enumerate(lines):
        if index in insertion_lines:
            output.append("\r\n" if lines[index - 1].endswith("\r\n") else "\n")

        output.append(line)

    return "".join(output)


def iter_python_files(paths: list[str]) -> list[Path]:
    """引数のパス（ファイルまたはフォルダ）から .py ファイルを列挙する。仮想環境のフォルダは除く。

    Raises:
        ValueError: フォルダでも .py ファイルでもないパスがある場合。検査せずに成功したことにしないため。
    """
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(
                p
                for p in sorted(path.rglob("*.py"))
                if not any(part.startswith(".venv") for part in p.relative_to(path).parts)
            )
        elif path.is_file() and path.suffix == ".py":
            files.append(path)
        else:
            raise ValueError(f"フォルダまたは .py ファイルを指定してください: {raw}")

    return files


def main(argv: list[str] | None = None) -> int:
    """コマンドラインから実行する。

    Returns:
        終了コード。--check で整形が必要なファイルがあれば 1。
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--check", action="store_true", help="書き換えずに、整形が必要なファイルがあるかだけ確認する")
    args = parser.parse_args(argv)
    try:
        files = iter_python_files(args.paths)
    except ValueError as error:
        parser.error(str(error))

    changed: list[Path] = []
    for path in files:
        # 改行コードを変えないよう、読み書きの両方で変換を止める
        original = path.read_text(encoding="utf-8", newline="")
        formatted = insert_block_blank_lines(original)
        if formatted == original:
            continue

        changed.append(path)
        if not args.check:
            path.write_text(formatted, encoding="utf-8", newline="")

    for path in changed:
        sys.stdout.write(f"{'would reformat' if args.check else 'reformatted'}: {path}\n")

    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
