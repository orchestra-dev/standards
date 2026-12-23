from pathlib import Path, PurePosixPath

from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from std.collections import FrozenList

from standards_rust.languages.resolved_rules import adjusted, syntax_policy
from standards_rust.rules.fn_lines import within_limit


def written_fn(rows: int) -> str:
    return "fn f(\n    x: i32,\n) { x;\n" + "    x;\n" * rows + "}\n"


def test_body_budget_ignores_signature_comments_and_layout() -> None:
    source = written_fn(37).replace(
        "}\n",
        """    /* body comment
       /* nested comment */
    */
    let _ = (
        x,
    );
}
""",
    )
    assert FrozenList(within_limit(source)) == FrozenList()
    shorter = source.replace("    x;\n", "", 1)
    assert FrozenList(within_limit(shorter)) == FrozenList(((1, 0),))


def test_body_budget_keeps_flow_and_literal_rows() -> None:
    source = written_fn(27).replace(
        "}\n",
        """    let _ = || {
        if x > 0 {
            match x {
                _ => 1,
            }
        }
    };
    let _ = r#"

)
"#;
}
""",
    )
    assert FrozenList(within_limit(source)) == FrozenList(((1, 0),))
    longer = source.replace(')\n"#;', ')\n// payload\n"#;')
    assert FrozenList(within_limit(longer)) == FrozenList()


def test_scan_joins_function_starts_in_character_columns(
    tmp_path: Path,
) -> None:
    path = PurePosixPath("lib.rs")
    prefix = "fn outer() { let café = 0; "
    source = prefix + written_fn(37) + "}\n"
    _ = (tmp_path / path).write_bytes(source.replace("\n", "\r\n").encode())
    outer = Match(
        path=path, line=1, column=0, rule="fn-lines", message="", item=UNNAMED
    )
    inner = Match(
        path=path,
        line=1,
        column=len(prefix),
        rule="fn-lines",
        message="",
        item=UNNAMED,
    )
    matches = FrozenList((outer, inner))
    assert syntax_policy(tmp_path).adjusted(matches) == FrozenList((outer,))
    assert adjusted(
        matches,
        reports=FrozenList(),
        project=PurePosixPath(tmp_path),
        codecs=FrozenList(),
    ) == FrozenList((outer,))


def test_scan_retains_unproven_candidates(tmp_path: Path) -> None:
    path = PurePosixPath("lib.rs")
    match = Match(
        path=path, line=1, column=0, rule="fn-lines", message="", item=UNNAMED
    )
    candidates = FrozenList((match,))
    policy = syntax_policy(tmp_path)
    assert policy.adjusted(candidates) == candidates
    _ = (tmp_path / path).write_text("fn f() { let x = ; }\n")
    assert policy.adjusted(candidates) == candidates
    _ = (tmp_path / path).write_bytes(b"fn f() { /*\xff*/ }\n")
    assert policy.adjusted(candidates) == candidates
