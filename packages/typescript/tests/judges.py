from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Callable, Iterable

import std.result
from checks.base import ast_grep
from checks.base.exceptions import UNUSED
from checks.base.git_index import matching
from checks.base.values import Outcome, normalized
from checks.languages.judging import readable
from checks.languages.policies import policy_judged
from checks.rules.repository import policy
from checks.runtime import schemas
from standards_testkit.helpers import STANDARDS, excepted, ok, posix_paths
from standards_testkit.scans import scan_judged
from standards_typescript.languages import typescript
from standards_typescript.rules import knip, staleness, tool_output
from standards_typescript.rules.staleness import Audit
from std.codec import Json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from standards_testkit.catalogued import Case, Recorded

from tests import texts
from tests.cases import SCANS

type Project = OrderedMapping[str, str]
type Judge = Callable[[Case, Project], Result[Outcome, Malformed]]

INSPECTION: Final = "oxlint.inspection.json"
RESOLVED: Final = FrozenOrderedDict.of({
    typescript.OXLINT: "oxlint.project.json",
    f"{typescript.OXLINT}#inspection": INSPECTION,
    f"{typescript.STANDARD}/{typescript.OXLINT}": "oxlint.standard.json",
})


def scripts(project: Project) -> FrozenList[PurePosixPath]:
    paths = posix_paths(project)
    return FrozenList.of(matching(paths, globs=typescript.SCRIPTS))


def output(case: Case, name: str) -> Recorded:
    found = case.recorded.get(name)
    assert found is not None
    return found


def text(case: Case, name: str) -> str:
    found = case.recorded.get(name)
    return found.text if found else ""


def audit(case: Case, report: str, scope: str) -> Audit:
    listed = typescript.listed_paths(text(case, scope))
    return Audit(
        report=typescript.read_lint_report(text(case, report)),
        scope=FrozenOrderedSet.of(listed),
    )


def lint_audit(case: Case, project: Project) -> Result[Outcome, Malformed]:
    exceptions = excepted(project)
    if next(staleness.globs("lint", exceptions=exceptions), None) is None:
        return Ok(Outcome())
    imported = "oxlint-audit-imports.json" in case.recorded
    rules = case.recorded.get("oxlint-rules.json")
    found = typescript.lint_audit(
        audit(case, "oxlint-audit.json", "oxlint-audit-files"),
        imports=audit(
            case,
            "oxlint-audit-imports.json",
            "oxlint-audit-import-files",
        )
        if imported
        else None,
        rules=rules.text if rules else None,
    )
    return staleness.lint(found, files=scripts(project), exceptions=exceptions)


@std.result.do
def joined(
    outcomes: Iterable[Result[Outcome, Malformed]],
) -> std.result.Steps[Outcome, Malformed]:
    loaded = yield from collected(FrozenList.of(outcomes))
    return tool_output.joined(loaded)


def linted(case: Case, project: Project) -> Result[Outcome, Malformed]:
    reports = FrozenList.of(
        texts.oxlint(found.text, found.status)
        for name in ("oxlint.json", "oxlint-imports.json")
        if (found := case.recorded.get(name)) is not None
    )
    return joined((*reports, lint_audit(case, project)))


def unused(case: Case, _: Project) -> Result[Outcome, Malformed]:
    found = output(case, "knip.json")
    return texts.knip(found.text, found.status)


def knip_audit(case: Case, project: Project) -> Result[Outcome, Malformed]:
    exceptions = excepted(project)
    if next(staleness.globs(UNUSED, exceptions=exceptions), None) is None:
        return Ok(Outcome())
    return staleness.knip(
        FrozenList.of(
            typescript.decoded_knip(text(case, name))
            for name in ("knip-audit.json", "knip-tests-audit.json")
        ),
        exceptions=exceptions,
    )


def unused_tests(case: Case, project: Project) -> Result[Outcome, Malformed]:
    found = output(case, "knip-tests.json")
    hints = Json(list[knip.KnipHint]).parse(text(case, "knip-tests.hints.json"))
    return joined((
        texts.knip(found.text, found.status),
        knip.stale(hints, exceptions=excepted(project)),
        knip_audit(case, project),
    ))


def scanned(case: Case, project: Project) -> Result[Outcome, Malformed]:
    report = "".join(
        found.text
        for name in SCANS
        if (found := case.recorded.get(name)) is not None
    )
    records = schemas.known(schemas.DECODERS, wanted=ast_grep.wanted(report))
    return scan_judged(
        ast_grep.Scanned(report=report, files=scripts(project)),
        exceptions=excepted(project),
        records=records,
    )


def formatted(case: Case, _: Project) -> Result[Outcome, Malformed]:
    found = output(case, "oxfmt.txt")
    lines = FrozenList.of(found.text.splitlines())
    findings = FrozenList.of(
        tool_output.unformatted(
            PurePosixPath(normalized(line)) for line in lines if line
        )
    )
    return Ok(Outcome(lines=lines, status=found.status, findings=findings))


def typed(case: Case, _: Project) -> Result[Outcome, Malformed]:
    found = output(case, "effect-tsgo.txt")
    lines = FrozenList.of(found.text.splitlines())
    findings = FrozenList.of(tool_output.compiled(lines))
    return Ok(Outcome(lines=lines, status=found.status, findings=findings))


def shared_text(
    case: Case,
    project: Project,
    path: PurePosixPath,
) -> Result[str | None, Malformed]:
    written = path.as_posix()
    if written in RESOLVED.values():
        return Ok(text(case, written))
    if path.is_absolute():
        return readable(Path(path.anchor), path=path)
    return Ok(project.get(written))


def validated(case: Case, project: Project) -> Outcome:
    match found := typescript.inspection_outcome(
        text(case, INSPECTION), exceptions=excepted(project)
    ):
        case Err(error):
            return Outcome(
                lines=FrozenList(f"exceptions: {error.message}"),
                status=1,
            )
        case _:
            return found.value


def rejected(case: Case, project: Project) -> Outcome | None:
    printed = FrozenList.of(
        case.recorded.get(name)
        for name in RESOLVED.values()
        if name != INSPECTION
    )
    failed = next(
        (found for found in printed if found is None or found.status),
        None,
    )
    if failed is None and all(printed):
        return None
    found = validated(case, project)
    shown = FrozenList.of(failed.text.splitlines()) if failed else FrozenList()
    return Outcome(lines=shown + found.lines, status=1, findings=found.findings)


@do
def policed(case: Case, project: Project) -> Steps[Outcome, Malformed]:
    configured = typescript.OXLINT in project
    failed = rejected(case, project) if configured else None
    if failed is not None:
        return failed
    asked = policy.Policy(
        configuration=typescript.STANDARD_POLICY.configuration,
        standards=STANDARDS.as_posix(),
        files=posix_paths(project),
        resolved=RESOLVED if configured else FrozenOrderedDict(),
    )

    @do
    def entry(path: PurePosixPath) -> Steps[tuple[str, str] | None, Malformed]:
        found = yield from shared_text(case, project, path)
        return (path.as_posix(), found) if found is not None else None

    contents = yield from collected(
        entry(path)
        for path in policy.paths(asked, exceptions=excepted(project))
    )
    found = FrozenOrderedDict.of_pairs(
        item for item in contents if item is not None
    )
    outcome = yield from policy_judged(
        asked,
        standard=typescript.STANDARD_POLICY,
        found=found,
    )
    return outcome


JUDGES: Final = FrozenOrderedDict[str, Judge](
    ("exceptions", policed),
    ("format", formatted),
    ("lint", linted),
    ("rules", scanned),
    ("types", typed),
    ("unused", unused),
    ("unused-tests", unused_tests),
)


def judged(case: Case, project: Project) -> Outcome:
    judge = JUDGES.get(case.check)
    assert judge is not None
    return ok(judge(case, project))
