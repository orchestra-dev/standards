from pathlib import PurePosixPath
from typing import Final

from checks.base.values import Finding, Outcome
from standards_testkit.helpers import decode_json, ok
from std.collections import FrozenList

from standards_typescript.languages.typescript import (
    KnipFile,
    KnipItem,
    OxlintItem,
    OxlintReport,
    knip_group,
    knip_row,
    oxlint_diagnostics,
)
from standards_typescript.rules.tool_output import (
    KNIP_KINDS,
    OxlintDiagnostic,
    compiled,
    knip_findings,
    oxlint_finding,
    oxlint_line,
    unformatted,
)
from tests.texts import knip, oxlint, refusal

DIAGNOSTIC: Final = """{
    "message": "no",
    "code": "eslint(no-var)",
    "severity": "error",
    "filename": "src\\\\a.ts",
    "labels": [
        {"span": {"line": 3, "column": 5}},
        {"span": {"line": 9, "column": 1}}
    ]
}"""
BARE: Final = '{"message": "bare", "severity": "warning", "filename": "b.ts"}'
ROW: Final = """{
    "file": "src\\\\a.ts",
    "owners": [{"name": "team"}],
    "exports": [{"name": "x", "line": 4}, {"name": "y"}],
    "duplicates": [[{"name": "p", "line": 2}, {"name": "q"}]],
    "newKind": [{"name": "z"}],
    "cycles": [[]]
}"""


def diagnostic(text: str) -> OxlintDiagnostic:
    item = decode_json(text, schema=OxlintItem)
    [found] = oxlint_diagnostics(OxlintReport(diagnostics=FrozenList(item)))
    return found


def symbol(text: str) -> KnipItem:
    return decode_json(text, schema=KnipItem)


def test_unformatted_names_each_path_oxfmt_lists() -> None:
    assert FrozenList.of(
        unformatted((
            PurePosixPath("src/a.ts"),
            PurePosixPath("b c.ts"),
            PurePosixPath("src/d.ts"),
        ))
    ) == FrozenList.of(
        Finding(
            rule="oxfmt",
            message="not formatted as oxfmt formats it; fix: run oxfmt on it",
            path=PurePosixPath(path),
        )
        for path in ("src/a.ts", "b c.ts", "src/d.ts")
    )


def test_compiled_reads_located_and_global_errors() -> None:
    assert FrozenList.of(
        compiled((
            "src/a.ts(4,7): error TS2322: Type 'x' is not assignable.",
            "error TS5083: Cannot read file.",
            "src/a.ts(4,7): warning TS1: no",
            "  continued line",
        ))
    ) == (
        Finding(
            rule="TS2322",
            message="Type 'x' is not assignable.",
            path=PurePosixPath("src/a.ts"),
            line=4,
        ),
        Finding(
            rule="TS5083",
            message="Cannot read file.",
            path=None,
            line=None,
        ),
    )


def test_an_oxlint_diagnostic_becomes_a_finding_and_a_line() -> None:
    assert oxlint_finding(diagnostic(DIAGNOSTIC)) == Finding(
        rule="eslint(no-var)",
        message="no",
        path=PurePosixPath("src/a.ts"),
        line=3,
    )
    assert oxlint_line(diagnostic(DIAGNOSTIC)) == (
        "src/a.ts:3:5: no [Error/eslint(no-var)]"
    )
    assert oxlint_finding(diagnostic(BARE)) == Finding(
        rule="oxlint",
        message="bare",
        path=PurePosixPath("b.ts"),
        line=None,
    )
    assert oxlint_line(diagnostic(BARE)) == "b.ts: bare [Warning/oxlint]"


def test_an_oxlint_report_keeps_its_status() -> None:
    text = f'{{"diagnostics": [{DIAGNOSTIC}, {BARE}]}}'
    assert ok(oxlint(text, 1)) == Outcome(
        lines=FrozenList(
            "src/a.ts:3:5: no [Error/eslint(no-var)]",
            "b.ts: bare [Warning/oxlint]",
        ),
        status=1,
        findings=FrozenList(
            Finding(
                rule="eslint(no-var)",
                message="no",
                path=PurePosixPath("src/a.ts"),
                line=3,
            ),
            Finding(
                rule="oxlint",
                message="bare",
                path=PurePosixPath("b.ts"),
                line=None,
            ),
        ),
    )
    assert ok(oxlint('{"diagnostics": []}', 0)) == Outcome()
    assert refusal(oxlint("not json", 0))


def test_knip_symbols_are_named_with_their_namespace() -> None:
    [first] = knip_group(symbol('{"name": "a"}'))
    [spaced] = knip_group(symbol('{"name": "a", "namespace": "ns"}'))
    [blank] = knip_group(symbol('{"name": "a", "namespace": ""}'))
    assert first.named() == "a"
    assert spaced.named() == "ns.a"
    assert blank.named() == "a"
    pair = (symbol('{"name": "a"}'), symbol('{"name": "b", "line": 2}'))
    group = FrozenList.of(knip_group(pair))
    assert len(group) == 2


def test_knip_findings_name_each_kind_of_a_row() -> None:
    row = knip_row(decode_json(ROW, schema=KnipFile))
    assert FrozenList.of(knip_findings(row)) == (
        Finding(
            rule="knip/exports",
            message="unused export `x`",
            path=PurePosixPath("src/a.ts"),
            line=4,
        ),
        Finding(
            rule="knip/exports",
            message="unused export `y`",
            path=PurePosixPath("src/a.ts"),
            line=None,
        ),
        Finding(
            rule="knip/duplicates",
            message="duplicate export `p, q`",
            path=PurePosixPath("src/a.ts"),
            line=2,
        ),
        Finding(
            rule="knip/newKind",
            message="newKind `z`",
            path=PurePosixPath("src/a.ts"),
            line=None,
        ),
    )
    assert KNIP_KINDS.get("files") == "unused file"


def test_a_knip_report_gives_the_findings_of_every_row() -> None:
    text = """{"issues": [
        {"file": "a.ts", "files": [{"name": "a.ts"}]},
        {"file": "b.ts", "types": [{"name": "T", "line": 1}]}
    ]}"""
    assert ok(knip(text)).findings == (
        Finding(
            rule="knip/files",
            message="unused file `a.ts`",
            path=PurePosixPath("a.ts"),
            line=None,
        ),
        Finding(
            rule="knip/types",
            message="unused exported type `T`",
            path=PurePosixPath("b.ts"),
            line=1,
        ),
    )
    assert refusal(knip("{}"))
