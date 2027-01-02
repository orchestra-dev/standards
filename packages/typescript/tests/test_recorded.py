from pathlib import Path
from typing import Final

import pytest
from checks.base.pins import PinName
from checks.plan.declaration import Finished, Invocation, Tools
from standards_testkit.catalogued import Case, Recorded
from standards_testkit.helpers import PINS, decode_json, ok
from standards_testkit.recorded import Recording, encoded
from standards_testkit.recordings import Recorder, decoded, record, stale
from standards_testkit.shells import faked
from standards_typescript.languages.typescript import OxlintItem, OxlintReport
from std import runtime
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.record import amend, to
from std.result import value

from tests.cases import CASES, RECORDED
from tests.record.program import COMMAND, OUTPUTS, PROJECTIONS, oxlint

TARGET: Final = next(case for case in CASES if case.record == "bitwise")
OTHER: Final = amend(
    TARGET, to(Case, rule="lint/eslint/no-alert", record="alert")
)


def test_each_typescript_recording_names_the_pinned_tool_versions() -> None:
    versions = PINS
    assert FrozenList(stale(RECORDED, versions=versions, command=COMMAND)) == ()


def diagnostic(code: str, *, message: str = "found") -> OxlintItem:
    return OxlintItem(
        filename="masked.ts",
        severity="error",
        code=f"eslint({code})",
        message=message,
    )


def captured(
    folder: Path,
    *,
    cases: OrderedSequence[Case],
    findings: OrderedSequence[OxlintItem],
) -> bytes:
    def launch(_: Invocation) -> Finished:
        report = OxlintReport(
            diagnostics=FrozenList(findings),
            number_of_rules=len(cases),
            start_time=0.1 * len(cases),
        )
        wire = ok(Json(OxlintReport).render(report))
        return Finished(status=1 if findings else 0, stdout=wire.encode())

    def run_check(project: Path, *, check: str, tools: Tools) -> str:
        logs = project.parent / "logs"
        logs.mkdir()
        output = logs / "oxlint.json"
        result = value(
            tools.run(
                Invocation(
                    argv=FrozenList(("oxlint", check)),
                    cwd=str(project),
                    env=FrozenOrderedDict(),
                    output=str(output),
                )
            )
            > runtime.run
        )
        _ = output.write_bytes(result.stdout)
        _ = (logs / "knip.json").write_bytes(result.stdout)
        return str(logs)

    recorder = Recorder(
        laid=Case.sources,
        folder=folder,
        outputs=OUTPUTS,
        projections=PROJECTIONS,
        tools=faked(launch),
    )
    names = record(
        recorder, cases=cases, scratch=folder / "runs", run_check=run_check
    )
    assert names == FrozenList(case.record for case in cases)
    return (folder / "bitwise.json").read_bytes()


@pytest.mark.parametrize(
    "kept",
    FrozenList((
        FrozenList[OxlintItem](),
        FrozenList((diagnostic("no-bitwise"),)),
    )),
)
def test_removing_another_rule_keeps_the_cases_bytes(
    tmp_path: Path,
    kept: OrderedSequence[OxlintItem],
) -> None:
    first = captured(
        tmp_path / "both",
        cases=FrozenList((OTHER, TARGET)),
        findings=FrozenList((diagnostic("no-alert"), *kept)),
    )
    second = captured(
        tmp_path / "own", cases=FrozenList((TARGET,)), findings=kept
    )
    assert first == second
    recording = decoded(second.decode())
    assert "KNIP" not in recording.tools
    assert FrozenList(recording.outputs) == ("oxlint.json",)
    assert recording.tools.get("OXLINT") == PINS.OXLINT
    updated = amend(
        recording,
        to(
            Recording,
            tools=FrozenOrderedDict[PinName, str]((
                *recording.tools.items(),
                ("OXLINT", "1.0"),
            )),
        ),
    )
    assert ok(encoded(updated)) != ok(encoded(recording))
    report = recording.outputs.get("oxlint.json")
    assert report is not None
    assert report.status == (1 if kept else 0)
    assert decode_json(report.text, schema=OxlintReport) == OxlintReport(
        diagnostics=FrozenList(kept)
    )
    different = diagnostic("no-bitwise", message="changed")
    assert second != captured(
        tmp_path / "changed",
        cases=FrozenList((TARGET,)),
        findings=FrozenList((different,)),
    )


@pytest.mark.parametrize("status", FrozenList((-9, 1, 2)))
def test_a_producer_failure_cannot_be_filtered_into_a_pass(status: int) -> None:
    failed = Recorded(text='{"diagnostics":[]}', status=status)
    with pytest.raises(ValueError, match="producer exited"):
        _ = oxlint((failed,), TARGET.rule)


def test_an_invalid_report_cannot_leave_a_clean_recording() -> None:
    with pytest.raises(AssertionError, match="diagnostics"):
        _ = oxlint((Recorded(text="{}", status=0),), TARGET.rule)


def test_an_oxlint_diagnostic_without_a_rule_cannot_be_discarded() -> None:
    invalid = Recorded(
        text='{"diagnostics":[{"message":"bad input","filename":"x.ts","severity":"error"}]}',
        status=1,
    )
    with pytest.raises(ValueError, match="without a rule"):
        _ = oxlint((invalid,), TARGET.rule)
