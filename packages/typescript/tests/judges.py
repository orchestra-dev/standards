from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Callable, Iterable

from checks.base import ast_grep
from checks.base.exceptions import UNUSED
from checks.base.git_index import matching
from checks.base.values import Outcome, normalized
from checks.languages.judging import readable
from checks.languages.shared import policy_judged
from checks.rules.repository import policy
from checks.runtime import schemas
from standards_testkit.helpers import STANDARDS, excepted, ok, posix_paths
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from standards_testkit.catalogued import Case, Recorded

from standards_typescript.languages import payloads, typescript
from standards_typescript.rules import knip, staleness, tool_output
from standards_typescript.rules.drift import oxlint_validate
from standards_typescript.rules.staleness import Audit, LintAudit, LintRule
from tests import texts
from tests.cases import SCANS

type Project = OrderedMapping[str, str]
type Judge = Callable[[Case, Project], Result[Outcome, Malformed]]

INSPECTION: Final = "oxlint.inspection.json"
RESOLVED: Final = FrozenOrderedDict.of(
    {
        typescript.OXLINT: "oxlint.project.json",
        f"{typescript.OXLINT}#inspection": INSPECTION,
        f"{typescript.STANDARD}/{typescript.OXLINT}": "oxlint.standard.json",
    }
)


def scripts(project: Project) -> FrozenList[PurePosixPath]:
    return FrozenList(matching(posix_paths(project), globs=typescript.SCRIPTS))


def output(case: Case, name: str) -> Recorded:
    found = case.recorded.get(name)
    assert found is not None
    return found


def text(case: Case, name: str) -> str:
    found = case.recorded.get(name)
    return found.output if found else ""


def audit(case: Case, report: str, scope: str) -> Audit:
    return Audit(
        report=typescript.read_lint_report(text(case, report)),
        scope=FrozenOrderedSet(typescript.listed_paths(text(case, scope))),
    )


def lint_audit(case: Case, project: Project) -> Result[Outcome, Malformed]:
    exceptions = excepted(project)
    if next(staleness.globs("lint", exceptions=exceptions), None) is None:
        return Ok(Outcome())
    imported = "oxlint-audit-imports.json" in case.recorded
    rules = case.recorded.get("oxlint-rules.json")
    found = LintAudit(
        main=audit(case, "oxlint-audit.json", "oxlint-audit-files"),
        imports=audit(
            case,
            "oxlint-audit-imports.json",
            "oxlint-audit-import-files",
        )
        if imported
        else None,
        untyped_rules=payloads.decode_lint_rules(rules.output) >> FrozenList[LintRule]
        if rules
        else None,
    )
    return staleness.lint(found, files=scripts(project), exceptions=exceptions)


def joined(
    outcomes: Iterable[Result[Outcome, Malformed]],
) -> Result[Outcome, Malformed]:
    return collected(FrozenList(outcomes)) >> tool_output.joined


def linted(case: Case, project: Project) -> Result[Outcome, Malformed]:
    reports = FrozenList(
        texts.oxlint(found.output, found.status)
        for name in ("oxlint.json", "oxlint-imports.json")
        if (found := case.recorded.get(name)) is not None
    )
    return joined((*reports, lint_audit(case, project)))


def unused(case: Case, _: Project) -> Result[Outcome, Malformed]:
    found = output(case, "knip.json")
    return texts.knip(found.output, found.status)


def knip_audit(case: Case, project: Project) -> Result[Outcome, Malformed]:
    exceptions = excepted(project)
    if next(staleness.globs(UNUSED, exceptions=exceptions), None) is None:
        return Ok(Outcome())
    return staleness.knip(
        FrozenList(
            typescript.decoded_knip(text(case, name))
            for name in ("knip-audit.json", "knip-tests-audit.json")
        ),
        exceptions=exceptions,
    )


def unused_tests(case: Case, project: Project) -> Result[Outcome, Malformed]:
    found = output(case, "knip-tests.json")
    hints = (
        json.decode(text(case, "knip-tests.hints.json")) >> as_type[list[knip.KnipHint]]
    )
    return joined(
        (
            texts.knip(found.output, found.status),
            knip.stale(hints, exceptions=excepted(project)),
            knip_audit(case, project),
        )
    )


def scanned(case: Case, project: Project) -> Result[Outcome, Malformed]:
    report = "".join(
        found.output for name in SCANS if (found := case.recorded.get(name)) is not None
    )
    return ast_grep.run(
        ast_grep.Scanned(report=report, files=scripts(project)),
        exceptions=excepted(project),
        records=schemas.known(schemas.DECODERS, wanted=ast_grep.wanted(report)),
    )


def formatted(case: Case, _: Project) -> Result[Outcome, Malformed]:
    found = output(case, "oxfmt.txt")
    lines = FrozenList(found.output.splitlines())
    findings = FrozenList(
        tool_output.unformatted(
            PurePosixPath(normalized(line)) for line in lines if line
        )
    )
    return Ok(Outcome(lines=lines, status=found.status, findings=findings))


def typed(case: Case, _: Project) -> Result[Outcome, Malformed]:
    found = output(case, "effect-tsgo.txt")
    lines = FrozenList(found.output.splitlines())
    findings = FrozenList(tool_output.compiled(lines))
    return Ok(Outcome(lines=lines, status=found.status, findings=findings))


def shared_text(
    case: Case, project: Project, path: PurePosixPath
) -> Result[str | None, Malformed]:
    written = path.as_posix()
    if written in RESOLVED.values():
        return Ok(text(case, written))
    if path.is_absolute():
        return readable(Path(path.anchor), path=path)
    return Ok(project.get(written))


def validated(case: Case, project: Project) -> Outcome:
    inspection = payloads.decode_inspection(text(case, INSPECTION))
    match found := oxlint_validate(inspection, exceptions=excepted(project)):
        case Err(error):
            return Outcome(
                lines=FrozenList((f"exceptions: {error.message}",)),
                status=1,
            )
        case _:
            return found.value


def rejected(case: Case, project: Project) -> Outcome | None:
    printed = FrozenList(
        case.recorded.get(name) for name in RESOLVED.values() if name != INSPECTION
    )
    failed = next(
        (found for found in printed if found is None or found.status),
        None,
    )
    if failed is None and all(printed):
        return None
    found = validated(case, project)
    shown = FrozenList(failed.output.splitlines()) if failed else FrozenList()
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
        entry(path) for path in policy.paths(asked, exceptions=excepted(project))
    )
    found = FrozenOrderedDict(item for item in contents if item is not None)
    outcome = yield from policy_judged(
        asked,
        standard=typescript.STANDARD_POLICY,
        decoders=typescript.DECODERS,
        found=found,
    )
    return outcome


JUDGES: Final = FrozenOrderedDict[str, Judge](
    (
        ("exceptions", policed),
        ("format", formatted),
        ("lint", linted),
        ("rules", scanned),
        ("types", typed),
        ("unused", unused),
        ("unused-tests", unused_tests),
    )
)


def judged(case: Case, project: Project) -> Outcome:
    judge = JUDGES.get(case.check)
    assert judge is not None
    return ok(judge(case, project))
