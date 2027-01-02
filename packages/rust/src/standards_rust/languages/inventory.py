import os
from pathlib import Path, PurePosixPath
from typing import final

from checks.base.pins import Pins
from checks.base.values import Verdict
from checks.plan.declaration import Context
from checks.runtime.git import worktree
from checks.runtime.process import SUBPROCESSES
from std import blocking
from std.codec import Json, Tags
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.effect import Scope, Steps, Tracer, TracerPort, do
from std.files import STDOUT
from std.record import amend, record, to
from std.schema import Malformed

from standards_rust.languages.resolved import (
    AnalysisMode,
    analysed,
    filesystem_error,
)
from standards_rust.rules.resolved import Diagnostic, Report, Site, findings


@final
@record
class Request:
    project: Path
    output: Path
    jobs: int | None
    selected: FrozenOrderedSet[str]


@final
@record
class Summary:
    jobs: int
    reports: int
    rules: FrozenList[str]
    findings: FrozenList[Diagnostic]


@blocking.step
def prepared(
    root: Path,
    *,
    home: Path,
    logs: Path,
    pins: Pins,
    jobs: int,
) -> Context:
    return Context(
        project=root,
        standards=home,
        pins=pins,
        snapshot=worktree(root),
        logs=logs,
        jobs=jobs,
        tools=SUBPROCESSES,
        environment=FrozenOrderedDict.of(os.environ),
    )


def relative(diagnostic: Diagnostic, *, root: PurePosixPath) -> Diagnostic:
    site = diagnostic.site
    local = amend(site, to(Site, path=site.path.relative_to(root)))
    return amend(diagnostic, to(Diagnostic, site=local))


def summary(
    context: Context,
    *,
    reports: OrderedSequence[Report],
    selected: OrderedSet[str],
) -> Summary:
    root = PurePosixPath(context.project.as_posix())
    rows = findings(reports, project=root)
    return Summary(
        jobs=context.jobs,
        reports=len(reports),
        rules=FrozenList.of(selected),
        findings=FrozenList.of(
            relative(row, root=root) for row in rows if row.rule in selected
        ),
    )


@do
def published(
    context: Context,
    *,
    reports: OrderedSequence[Report],
    selected: OrderedSet[str],
) -> Steps[int, Malformed]:
    report = summary(context, reports=reports, selected=selected)
    line = yield from Json(Summary, tags=Tags.OMITTED).render(report)
    _ = yield from (f"{line}\n".encode() >> STDOUT).failing_as(filesystem_error)
    return 1 if report.findings else 0


@do
def inspected(
    context: Context,
    *,
    selected: OrderedSet[str],
    tracer: TracerPort,
) -> Steps[int | Verdict, Malformed, Scope]:
    mode = AnalysisMode.CHECK if selected else AnalysisMode.INVENTORY
    match reports := (
        yield from analysed(
            context, mode=mode, selected=selected, tracer=tracer
        )
    ):
        case Verdict() as failure:
            return failure
        case _ if not selected:
            return 0
        case _:
            writing = published(context, reports=reports, selected=selected)
            status = yield from Tracer.provides(tracer).provide(
                writing.traced("resolved.write")
            )
            return status
