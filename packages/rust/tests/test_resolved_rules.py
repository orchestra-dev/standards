from pathlib import Path, PurePosixPath

from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from checks.base.values import Failed, Reason, Verdict
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Ok

from standards_rust.languages.resolved_rules import (
    adjusted,
    current_policy,
    incomplete,
)
from standards_rust.rules.resolved import TargetKind
from tests.index_reports import DIGEST, SOURCE, evidence, index_at


def test_both_tools_keep_their_failure_and_remedy() -> None:
    syntax = Reason(text="scan failed", fix="repair the scan")
    compiler = Reason(text="compiler missing", fix="install the compiler")
    verdict = incomplete(
        Verdict(status=Failed(reason=syntax)),
        evidence=Verdict(status=Failed(reason=compiler)),
    )
    assert verdict.status == Failed(
        reason=Reason(
            text="compiler missing\nscan failed",
            fix="install the compiler\nrepair the scan",
        )
    )


def test_finite_index_keeps_other_checks_and_rejects_changed_source(
    tmp_path: Path,
) -> None:
    file = tmp_path / "lib.rs"
    _ = file.write_text(SOURCE)
    site = index_at(PurePosixPath(file))
    report = evidence(site, profile=TargetKind.BUILD)
    project = PurePosixPath(tmp_path)
    unrelated = Match(
        path=PurePosixPath("lib.rs"),
        line=1,
        column=0,
        rule="field-position",
        message="name the position",
        item=UNNAMED,
    )
    rows = FrozenList((unrelated,))
    fresh = adjusted(
        rows,
        reports=FrozenList((report,)),
        project=project,
        codecs=FrozenList(),
        index_digests=FrozenOrderedDict(((site.path, DIGEST),)),
    )
    assert fresh == rows
    policy = current_policy(
        FrozenList((report,)),
        project=project,
        codecs=FrozenList(),
        sources=FrozenOrderedDict(((site.path, SOURCE),)),
    )
    _ = file.write_text(SOURCE + "\n")
    changed = policy > runtime.run(core_limit=1)
    assert isinstance(changed, Ok)
    matches = changed.value.adjusted(rows)
    rules = FrozenOrderedSet(row.rule for row in matches)
    assert rules == FrozenOrderedSet((unrelated.rule, "construct-expr-index"))
