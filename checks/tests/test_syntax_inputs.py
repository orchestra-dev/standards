from pathlib import PurePosixPath

import pytest
from std.collections import FrozenList

from checks.languages.syntax_inputs import language, request
lazy from checks.base.ast_grep import RuleGrammar


@pytest.mark.parametrize(
    ("path_text", "grammar", "expected"),
    FrozenList((
        ("a.py", "python", "Python"),
        ("a.pyw", "python", "Python"),
        ("a.pyi", "python", "Python"),
        ("a.rs", "rust", "Rust"),
        ("a.ts", "typescript", "TypeScript"),
        ("a.mts", "typescript", "TypeScript"),
        ("a.tsx", "typescript", "Tsx"),
        ("a.tsx", "tsx", "Tsx"),
        ("a.js", "typescript", "JavaScript"),
        ("a.ts", "tsx", None),
        ("x.bin", "python", None),
        ("a.ts", "rust", None),
    )),
)
def test_selects_the_source_grammar(
    path_text: str,
    grammar: RuleGrammar,
    expected: str | None,
) -> None:
    assert language(PurePosixPath(path_text), grammar=grammar) == expected


def test_argument_digest_binds_the_exact_source_bytes_and_path() -> None:
    path = PurePosixPath("a.py")
    raw = request(path, grammar="python", data=b"x=1\r\n")
    changed = request(path, grammar="python", data=b"x=1\n")
    moved = request(PurePosixPath("b.py"), grammar="python", data=b"x=1\r\n")
    assert raw is not None
    assert changed is not None
    assert moved is not None
    assert raw.argument != changed.argument
    assert raw.argument != moved.argument
