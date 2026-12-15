from json import dumps
from pathlib import PurePosixPath
from typing import Final

from checks.base.values import Finding
from standards_rust.languages import payloads
from standards_rust.rules.cargo import (
    CompilerMessage,
    Diagnostic,
    DiagnosticCode,
    DiagnosticSpan,
    SpanRole,
)
from standards_rust.rules.tool_output import (
    ABORTING,
    EMITTED,
    REPORTED,
    clippy_finding,
    clippy_findings,
    primary,
    rendered_messages,
    tally,
)
from standards_testkit.helpers import decode_json
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.collections import ReadableMapping, ReadableSequence

from tests.texts import compiler_messages

ROOT: Final = "/work"
MAIN: Final = "/work/app/src/main.rs"


def span(
    file: str = MAIN,
    line: int | None = 3,
    *,
    role: SpanRole = SpanRole.PRIMARY,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "file_name": file,
        "line_start": line,
        "is_primary": role is SpanRole.PRIMARY,
    })


def record(
    text: str,
    *,
    level: str = "error",
    code: str | None = "clippy::unwrap_used",
    spans: ReadableSequence[ReadableMapping[str, object]] = (),
    rendered: str | None = None,
) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-message",
            "target": FrozenOrderedDict.of({"src_path": MAIN}),
            "message": FrozenOrderedDict.of({
                "level": level,
                "message": text,
                "code": FrozenOrderedDict.of({"code": code}) if code else None,
                "spans": FrozenList(spans),
                "rendered": rendered,
            }),
        }),
        default=dict,
    )


def messages(*lines: str) -> FrozenList[CompilerMessage]:
    return compiler_messages("\n".join(lines))


def diagnostic(text: str, *spans: DiagnosticSpan) -> Diagnostic:
    return Diagnostic(
        message=text,
        level="error",
        code=DiagnosticCode(code="rule"),
        spans=FrozenList(spans),
    )


def test_compiler_messages_keep_only_compiler_messages() -> None:
    artifact = dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-artifact",
            "manifest_path": "/work/app/Cargo.toml",
        }),
        default=dict,
    )
    (found,) = messages(artifact, "plain text", record("used `unwrap()`"))
    assert found.message.message == "used `unwrap()`"
    assert found.target.src_path == PurePosixPath(MAIN)
    assert messages() == FrozenList()


def test_the_primary_span_is_the_first_marked_primary() -> None:
    first = DiagnosticSpan(
        file_name="a.rs", role=SpanRole.SECONDARY, line_start=1
    )
    second = DiagnosticSpan(
        file_name="b.rs", role=SpanRole.PRIMARY, line_start=2
    )
    third = DiagnosticSpan(
        file_name="c.rs", role=SpanRole.PRIMARY, line_start=3
    )
    assert primary(diagnostic("x", first, second, third)) is second
    assert primary(diagnostic("x", first)) is None
    assert primary(diagnostic("x")) is None


def test_a_tally_is_the_summary_cargo_prints() -> None:
    assert ABORTING == "aborting due to"
    assert EMITTED == ("warning emitted", "warnings emitted")
    assert tally(diagnostic("aborting due to 2 previous errors"))
    assert tally(diagnostic("1 warning emitted"))
    assert tally(diagnostic("3 warnings emitted"))
    assert not tally(diagnostic("used `unwrap()`"))
    assert not tally(diagnostic("not aborting due to this"))
    assert not tally(diagnostic("warnings emitted here"))


def test_rendered_messages_skip_tallies_and_repeats() -> None:
    found = messages(
        record("a", rendered="error: a\n"),
        record("a", rendered="error: a\n"),
        record("b", rendered=None),
        record("aborting due to 1 previous error", rendered="abort\n"),
        record("1 warning emitted", rendered="tally\n"),
        record("c", rendered="error: c\n"),
    )
    assert rendered_messages(found) == "error: a\nerror: c\n"
    assert not rendered_messages(())


def test_a_clippy_finding_names_the_rule_path_and_line() -> None:
    message = diagnostic("used `unwrap()`")
    inside = DiagnosticSpan(file_name=MAIN, role=SpanRole.PRIMARY, line_start=3)
    assert clippy_finding(message, span=inside, root=ROOT) == Finding(
        rule="rule",
        message="used `unwrap()`",
        path=PurePosixPath("app/src/main.rs"),
        line=3,
    )
    bare = Diagnostic(message="unused", level="warning")
    assert clippy_finding(bare, span=inside, root=ROOT) == Finding(
        rule="rustc",
        message="unused",
        path=PurePosixPath("app/src/main.rs"),
        line=3,
    )


def test_a_clippy_finding_outside_the_project_names_no_path() -> None:
    message = diagnostic("missing")
    for file in ("/elsewhere/Cargo.toml", "../other/src/lib.rs"):
        outside = DiagnosticSpan(
            file_name=file, role=SpanRole.PRIMARY, line_start=1
        )
        assert clippy_finding(message, span=outside, root=ROOT) == Finding(
            rule="rule",
            message="missing",
        )


def test_clippy_findings_keep_reported_levels_with_a_primary_span() -> None:
    assert FrozenList(("error", "warning")) == REPORTED
    found = messages(
        record("used `unwrap()`", spans=(span(),)),
        record("used `unwrap()`", spans=(span(),)),
        record("unused", level="warning", code=None, spans=(span(line=4),)),
        record("noted", level="note", spans=(span(),)),
        record("nowhere", spans=(span(role=SpanRole.SECONDARY),)),
        record("aborting due to 1 previous error"),
    )
    assert clippy_findings(ROOT, messages=found) == FrozenList((
        Finding(
            rule="clippy::unwrap_used",
            message="used `unwrap()`",
            path=PurePosixPath("app/src/main.rs"),
            line=3,
        ),
        Finding(
            rule="rustc",
            message="unused",
            path=PurePosixPath("app/src/main.rs"),
            line=4,
        ),
    ))


def test_compiler_messages_decode_the_diagnostic() -> None:
    (found,) = messages(record("x", spans=(span(line=None),), rendered="r"))
    assert found.message == payloads.diagnostic(
        decode_json(
            dumps(
                FrozenOrderedDict.of({
                    "message": "x",
                    "level": "error",
                    "code": FrozenOrderedDict.of({
                        "code": "clippy::unwrap_used"
                    }),
                    "spans": [span(line=None)],
                    "rendered": "r",
                }),
                default=dict,
            ),
            schema=payloads.DiagnosticFields,
        ),
    )
