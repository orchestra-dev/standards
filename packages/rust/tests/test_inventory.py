from pathlib import Path, PurePosixPath

import pytest
from checks.base.values import Failed, Verdict
from checks.plan.declaration import Context
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.inventory import Summary, inspected
from standards_testkit.helpers import decode_json, ok
from standards_testkit.shells import faked, printed, real
from std import runtime, telemetry
from std.collections import FrozenList, FrozenOrderedSet
from std.record import amend, to
from std.result import Ok

from tests.crates import MANIFEST, crate


def test_wrong_compiler_cannot_emit_a_clean_summary(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    unavailable = faked(printed("other release"))
    given = real(tmp_path, tools=unavailable)
    request = inspected(
        given,
        selected=FrozenOrderedSet[str](("numeric-choice",)),
        tracer=telemetry.printed(),
    )
    verdict = ok(request > runtime.run)
    assert isinstance(verdict, Verdict)
    assert isinstance(verdict.status, Failed)
    assert verdict.status.reason is not None
    assert "rustc" in verdict.status.reason.text
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    ("rule", "status"),
    FrozenList((("numeric-choice", 1), ("drop-fn", 0))),
)
def test_only_the_selected_rules_change_the_status_and_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    rule: str,
    status: int,
) -> None:
    project = tmp_path / "project"
    crate(
        project,
        source=(
            "pub struct Reading { pub quantity: u8 }\n"
            '#[cfg(feature="enabled")]\n'
            "pub fn answer(found: bool) -> Reading { Reading { quantity: u8::from(found) } }\n"
            "#[cfg(test)] pub struct Saved { pub value: bool }\n"
        ),
    )
    _ = (project / "Cargo.toml").write_text(
        MANIFEST + "\n[features]\nenabled = []\n"
    )
    context = amend(real(project, tools=SUBPROCESSES), to(Context, jobs=2))
    request = inspected(
        context, selected=FrozenOrderedSet((rule,)), tracer=telemetry.printed()
    )
    assert (request > runtime.run(core_limit=1)) == Ok(status)
    captured = capsys.readouterr()
    summary = decode_json(captured.out, schema=Summary)
    assert (summary.jobs, summary.reports) == (2, 4)
    assert summary.rules == (rule,)
    assert not (context.logs / "inventory.json").exists()
    assert all(
        name in captured.err
        for name in (
            "resolved.driver",
            "resolved.build",
            "resolved.evidence",
            "resolved.write",
        )
    )
    if status:
        [finding] = summary.findings
        assert (finding.rule, finding.site.path, finding.site.line) == (
            rule,
            PurePosixPath("src/lib.rs"),
            3,
        )
    else:
        assert not summary.findings
