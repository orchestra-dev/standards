import sys
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from typing import Final
lazy from collections.abc import Iterable

from checks.base.pins import PinName
from checks.rules.repository import workflows
from checks.runtime.payloads import ActionlintPayload, actionlint_error
from checks.runtime.process import SUBPROCESSES
from standards_testkit.catalogued import Recorded
from standards_testkit.helpers import decode_json, ok
from standards_testkit.recorded import overlaid
from standards_testkit.recordings import (
    Recorder,
    RuleReports,
    ast_grep,
    check_run,
    checked_status,
    record,
)
from std.codec import as_value, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from standards_testkit.catalogued import Case

from standards_python.languages.tool_reports import RuffFinding
from tests.cases import CASES, EXAMPLE, RECORDED, SCANS

COMMAND: Final = (
    "(cd packages/python && uv run --frozen -q python -m tests.record)"
)
OUTPUTS: Final[FrozenOrderedDict[str, FrozenList[PinName]]] = (
    FrozenOrderedDict.of({
        "ruff.json": FrozenList(("RUFF",)),
        **FrozenOrderedDict(
            (scan, FrozenList(("AST_GREP",))) for scan in SCANS
        ),
        "actionlint.jsonl": FrozenList(("ACTIONLINT", "SHELLCHECK")),
    })
)


def ruff(reports: Iterable[Recorded], rule: str) -> Recorded:
    (report,) = reports
    items = decode_json(report.text, schema=FrozenList[RuffFinding])
    checked_status(report, expected=1 if items else 0)
    if any(not item.get("code") for item in items):
        message = "Ruff reported a failure without a rule code"
        raise ValueError(message)
    selected = FrozenList(item for item in items if item.get("code") == rule)
    return Recorded(
        text=ok(
            as_value[json.Value](selected, schema=FrozenList[RuffFinding])
            >> json.encode
        ),
        status=1 if selected else 0,
    )


def actionlint(reports: Iterable[Recorded], rule: str) -> Recorded:
    (report,) = reports
    lines = FrozenList(workflows.reported_lines(report.text))
    checked_status(report, expected=1 if lines else 0)
    selected = "".join(
        f"{line}\n"
        for line in lines
        if workflows.rule_of(
            actionlint_error(decode_json(line, schema=ActionlintPayload))
        )
        == rule
    )
    return Recorded(text=selected, status=1 if selected else 0)


PROJECTIONS: Final = FrozenOrderedDict.of({
    "lint": RuleReports(names=FrozenList(("ruff.json",)), select=ruff),
    "rules": RuleReports(names=SCANS, select=ast_grep),
    "workflows": RuleReports(
        names=FrozenList(("actionlint.jsonl",)), select=actionlint
    ),
})


def example(case: Case) -> OrderedMapping[str, str]:
    return overlaid(EXAMPLE, files=case.sources(), removed=case.removed)


def main() -> int:
    wanted = FrozenOrderedSet(sys.argv[1:])
    scratch = Path(mkdtemp(prefix="recorded."))
    recorder = Recorder(
        laid=example,
        folder=RECORDED,
        outputs=OUTPUTS,
        projections=PROJECTIONS,
        tools=SUBPROCESSES,
    )
    cases = FrozenList(
        case for case in CASES if not wanted or case.record in wanted
    )
    names = record(
        recorder,
        cases=cases,
        scratch=scratch,
        run_check=check_run("python"),
    )
    _ = sys.stdout.write(f"recorded {len(names)} cases in {RECORDED}\n")
    rmtree(scratch)
    return 0
