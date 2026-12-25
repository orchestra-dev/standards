from typing import Final
lazy from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenList, FrozenOrderedDict

CONSTRUCTS: Final = FrozenOrderedDict.of({
    "construct-expr-if-let": (
        "pub const fn chained(first: Option<u8>, second: Option<u8>) -> u8 {"
        " if let Some(a) = first && let Some(b) = second"
        " { a.saturating_add(b) } else { 0 } }"
    ),
    "construct-expr-while-let": (
        "pub fn drained(mut jobs: Jobs, open: Gate) {"
        " while let Some(job) = jobs.next() && open.is_open() { job.run(); } }"
    ),
    "construct-generics-where": (
        "pub fn shown<T>(value: T) -> Label where T: Display"
        " { Label::from(value.to_string()) }"
    ),
    "construct-item-trait": (
        "pub trait Area { fn area(&self) -> u64; const SIDES: u8; type Unit; }"
    ),
    "construct-item-foreign-mod": (
        'extern "C" { fn abs(input: i32) -> i32; static errno: i32;'
        " type Handle; }"
    ),
    "construct-pat-ident-ref": (
        "pub fn tail(bytes: &[u8]) -> Tail"
        " { match bytes { [ref remaining @ ..] => Tail::from(remaining) } }"
    ),
    "lifetime": (
        "pub fn shows(f: &mut fmt::Formatter<'static>) -> fmt::Result"
        ' { f.write_str("guard") }'
    ),
})


def test_each_overlapping_construct_has_one_finding(tmp_path: Path) -> None:
    project = tracked_project(
        tmp_path / "project",
        files=FrozenOrderedDict.of({
            "src/lib.rs": "".join(f"{line}\n" for line in CONSTRUCTS.values()),
        }),
    )
    verdict = checked(
        "rust",
        check="rules",
        given=real(project, tools=SUBPROCESSES),
    )
    found = FrozenList(
        (finding.line, finding.rule) for finding in verdict.findings
    )
    assert FrozenList(sorted(found)) == FrozenList(enumerate(CONSTRUCTS, 1))
