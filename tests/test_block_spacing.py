"""インデントが戻る箇所の空行の規約（AGENTS.md）と、その整形ツールのテスト。"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "insert_block_blank_lines", ROOT / "tools" / "insert_block_blank_lines.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load tools/insert_block_blank_lines.py")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # ブロックの後に空行を入れる
        ("for x in y:\n    f(x)\ng()\n", "for x in y:\n    f(x)\n\ng()\n"),
        # ネストの中や、ガード節の後にも入れる
        (
            "def f(x):\n    if x:\n        return 1\n    return 2\n",
            "def f(x):\n    if x:\n        return 1\n\n    return 2\n",
        ),
        # 複数の段を一度に戻る場合も、入れる空行は 1 つ
        ("for x in y:\n    if x:\n        f()\ng()\n", "for x in y:\n    if x:\n        f()\n\ng()\n"),
        # 直前のコメントは次の行の説明として、コメントの前に空行を入れる
        ("if a:\n    b()\n# 説明 1\n# 説明 2\nc()\n", "if a:\n    b()\n\n# 説明 1\n# 説明 2\nc()\n"),
        # ブロックの中のコメントは、ブロックの一部として扱う
        ("if a:\n    b()\n    # 補足\nc()\n", "if a:\n    b()\n    # 補足\n\nc()\n"),
        # # で始まっていても、文字列の一部ならコメントとして扱わない
        ('if a:\n    b = """\n# 見出し"""\nc()\n', 'if a:\n    b = """\n# 見出し"""\n\nc()\n'),
        ('if a:\n    b = """\n# 見出し"""  # 補足\nc()\n', 'if a:\n    b = """\n# 見出し"""  # 補足\n\nc()\n'),
        # 改行コードは前の行に合わせる
        ("if a:\r\n    b()\r\nc()\r\n", "if a:\r\n    b()\r\n\r\nc()\r\n"),
    ],
)
def test_blank_line_is_inserted_after_block(source: str, expected: str) -> None:
    assert tool.insert_block_blank_lines(source) == expected
    assert tool.insert_block_blank_lines(expected) == expected


@pytest.mark.parametrize(
    "source",
    [
        "",
        # else / elif / except / finally / case の前には入れない
        "if a:\n    b()\nelif c:\n    d()\nelse:\n    e()\n",
        "try:\n    a()\nexcept E:\n    b()\nfinally:\n    c()\n",
        "match x:\n    case 1:\n        a()\n    case _:\n        b()\n",
        "match x:\n    case 1:\n        if a:\n            b()\n    # 説明\n    case (2):\n        c()\n",
        # 複数の段を戻った先が else の場合も同じ
        "for x in y:\n    if x:\n        f()\nelse:\n    g()\n",
        # 既に空行がある
        "if a:\n    b()\n\nc()\n",
        "if a:\n    b()\n\n# 説明\nc()\n",
        # ブロックの後に文がない
        "if a:\n    b()",
        "if a:\n    b()\n# 説明\n",
    ],
)
def test_source_is_unchanged_when_blank_line_is_not_needed(source: str) -> None:
    assert tool.insert_block_blank_lines(source) == source


@pytest.mark.parametrize("statement", ["case = 1", "case(1)", "case: int = 1", "case[0]: int = 1"])
def test_name_case_is_not_treated_as_match_clause(statement: str) -> None:
    after_if = f"if a:\n    b()\n{statement}\n"
    after_match = f"match x:\n    case 1:\n        a()\n{statement}\n"
    in_match_clause = f"match x:\n    case 1:\n        if a:\n            b()\n        {statement}\n"

    assert tool.insert_block_blank_lines(after_if) == f"if a:\n    b()\n\n{statement}\n"
    assert tool.insert_block_blank_lines(after_match) == f"match x:\n    case 1:\n        a()\n\n{statement}\n"
    assert (
        tool.insert_block_blank_lines(in_match_clause)
        == f"match x:\n    case 1:\n        if a:\n            b()\n\n        {statement}\n"
    )


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c"])
def test_special_line_separator_does_not_shift_insertion(separator: str) -> None:
    head = f's = "{separator}"  # {separator}\n'

    assert tool.insert_block_blank_lines(f"{head}if a:\n    b()\nc()\nd()\n") == f"{head}if a:\n    b()\n\nc()\nd()\n"


def test_form_feed_between_statements_does_not_shift_insertion() -> None:
    assert tool.insert_block_blank_lines("x = 1\n\x0cif a:\n    b()\nc()\n") == "x = 1\n\x0cif a:\n    b()\n\nc()\n"


def test_check_mode_reports_without_writing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "sample.py"
    target.write_bytes(b"if a:\n    b()\nc()\n")

    assert tool.main(["--check", str(tmp_path)]) == 1
    assert target.read_bytes() == b"if a:\n    b()\nc()\n"
    assert capsys.readouterr().out == f"would reformat: {target}\n"


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_file_is_rewritten_without_changing_newlines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], newline: bytes
) -> None:
    target = tmp_path / "sample.py"
    target.write_bytes(newline.join([b"if a:", b"    b()", b"c()", b""]))

    assert tool.main([str(target)]) == 0
    assert target.read_bytes() == newline.join([b"if a:", b"    b()", b"", b"c()", b""])
    assert capsys.readouterr().out == f"reformatted: {target}\n"
    assert tool.main(["--check", str(target)]) == 0
    assert capsys.readouterr().out == ""


def test_virtual_environment_is_excluded(tmp_path: Path) -> None:
    # 指定したフォルダより上の名前では除外しない
    root = tmp_path / ".venv-parent"
    (root / ".venv" / "lib").mkdir(parents=True)
    (root / ".venv" / "lib" / "installed.py").touch()
    (root / "own.py").touch()

    assert tool.iter_python_files([str(root)]) == [root / "own.py"]


@pytest.mark.parametrize("name", ["missing", "missing.py", "notes.txt"])
def test_path_that_cannot_be_checked_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    (tmp_path / "notes.txt").touch()

    with pytest.raises(SystemExit) as error:
        tool.main(["--check", str(tmp_path / name)])

    assert error.value.code == 2
    assert name in capsys.readouterr().err


def test_repository_follows_block_spacing_rule() -> None:
    files = tool.iter_python_files([str(ROOT / name) for name in ("src", "tests", "tools")])

    violations = [
        path.relative_to(ROOT).as_posix()
        for path in files
        if tool.insert_block_blank_lines(source := path.read_text(encoding="utf-8")) != source
    ]

    assert files
    assert violations == [], "uv run python tools/insert_block_blank_lines.py src tests tools で整形してください"
