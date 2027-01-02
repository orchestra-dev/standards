from functools import partial
from os.path import normpath
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterator

import std.result
from checks.plan.declaration import Context
from checks.runtime.adapters import scratch_directory
from checks.runtime.process import invoked
from std.codec import Json, JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.consumers import grouped
from std.effect import Effect, Scope, Steps, do, settled
from std.files import ensured_directory, write
from std.record import record, stateful
from std.result import Err, Ok, Result
from std.schema import Malformed

from standards_python.languages.files import symlinked
from standards_python.languages.tool_reports import Diagnostic, TypeReport
from standards_python.rules.failure_probes import ProbeDiagnostic

TYPE_INPUTS: Final = FrozenOrderedSet(".py", ".pyi", ".toml", ".json", ".jsonc")
DIAGNOSTICS: Final = FrozenOrderedSet(
    "reportArgumentType",
    "reportUnreachable",
    "reportUnknownVariableType",
    "reportUnknownArgumentType",
    "reportUnknownParameterType",
    "reportMissingImports",
    "reportUndefinedVariable",
    "reportInvalidTypeForm",
    "reportUnboundVariable",
    "reportPossiblyUnboundVariable",
)


def mapped(path: Path, *, repo: Path, scratch: Path) -> Path:
    return (
        scratch / path.relative_to(repo) if path.is_relative_to(repo) else path
    )


@final
@stateful
class Overlay:
    context: Context
    repo: Path
    project: Path
    config: Path | None
    sources: OrderedMapping[Path, str]


def input_paths(overlay: Overlay) -> FrozenOrderedSet[Path]:
    match overlay.context.snapshot:
        case Ok(snapshot):
            pass
        case _:
            return FrozenOrderedSet()
    tracked = FrozenOrderedSet.of(
        overlay.repo / entry.path
        for entry in snapshot.index
        if entry.path.suffix in TYPE_INPUTS or entry.path.name == "py.typed"
    )
    config = overlay.config
    return (
        tracked | FrozenOrderedSet(config)
        if config is not None and config.is_relative_to(overlay.repo)
        else tracked
    )


@do
def staged(
    scratch: Path,
    *,
    overlay: Overlay,
) -> Steps[None, OSError | Malformed]:
    links = input_paths(overlay) - FrozenOrderedSet.of(overlay.sources)
    for parent in FrozenOrderedSet.of(
        (scratch / path.relative_to(overlay.repo)).parent
        for path in (*links, *overlay.sources)
    ):
        yield from parent >> ensured_directory
    for path, text in overlay.sources.items():
        target = scratch / path.relative_to(overlay.repo)
        yield from text >> write(str, mode="exclusive") >> target
    for linked in links:
        destination = scratch / linked.relative_to(overlay.repo)
        yield from (destination >> symlinked(target=linked))


def settings(
    scratch: Path,
    *,
    overlay: Overlay,
) -> FrozenOrderedDict[str, JsonValue]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = overlay.config
    base = FrozenOrderedDict[str, JsonValue](
        ("ignore", FrozenList[str]()),
        ("baselineFile", str(scratch / "unused-baseline.json")),
        *((rule, "error") for rule in DIAGNOSTICS),
    )
    if config is None:
        return base
    merged = base | FrozenOrderedDict((
        "extends",
        str(mapped(config, repo=overlay.repo, scratch=scratch)),
    ))
    return (
        merged
        | FrozenOrderedDict((
            "extraPaths",
            (str(project / "src"), str(project)),
        ))
        if config.parent == overlay.context.logs.absolute()
        else merged
    )


type ProbeResults = FrozenOrderedDict[Path, FrozenList[ProbeDiagnostic]]


@final
@record
class LocatedDiagnostic:
    path: Path
    diagnostic: ProbeDiagnostic


def location(item: LocatedDiagnostic) -> Path:
    return item.path


def positioned(
    diagnostics: OrderedSequence[Diagnostic],
    *,
    paths: OrderedMapping[Path, Path],
) -> Iterator[LocatedDiagnostic]:
    for item in diagnostics:
        file = Path(item.get("file"))
        match paths.get(file), item.get("range"):
            case Path() as path, {"start": {"line": int() as line}}:
                yield LocatedDiagnostic(
                    path=path,
                    diagnostic=ProbeDiagnostic(
                        line=line,
                        code=item.get("rule", ""),
                        message=item.get("message"),
                    ),
                )
            case _:
                pass


@std.result.do
def reported(
    output: str,
    *,
    paths: OrderedMapping[Path, Path],
) -> std.result.Steps[ProbeResults, Malformed]:
    def probes(decoded: TypeReport) -> ProbeResults:
        diagnostics = positioned(decoded.get("generalDiagnostics"), paths=paths)
        indexed = diagnostics ^ grouped(by=location)
        return FrozenOrderedDict.of_pairs(
            (
                path,
                FrozenList.of(
                    item.diagnostic for item in indexed.get(path, ())
                ),
            )
            for path in paths.values()
        )

    report = yield from Json(TypeReport).parse(output)
    return probes(report)


@do
def analyzed(
    scratch: Path,
    *,
    overlay: Overlay,
    pythonpath: str,
) -> Steps[ProbeResults, Malformed | OSError]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = project / ".standards-failure-overlap.json"
    document = settings(scratch, overlay=overlay)
    rendered = yield from Json.render(document)
    yield from staged(scratch, overlay=overlay)
    yield from rendered >> write(str, mode="exclusive") >> config
    paths = FrozenOrderedDict.of_pairs(
        (mapped(path, repo=overlay.repo, scratch=scratch), path)
        for path in overlay.sources
    )
    finished = yield from invoked(
        overlay.context,
        argv=(
            "uvx",
            "-q",
            f"basedpyright@{overlay.context.pins.BASEDPYRIGHT}",
            "--project",
            str(config),
            "--pythonpath",
            pythonpath,
            "--outputjson",
            *map(str, paths),
        ),
        cwd=str(project),
    )
    if finished.status not in {0, 1}:
        yield from Err(
            Malformed(
                message=(
                    f"basedpyright overlay exited {finished.status}:"
                    f" {finished.stderr.decode(errors='replace').strip()}"
                )
            )
        )
    output = finished.stdout.decode(errors="replace")
    diagnostics = yield from reported(output, paths=paths)
    return diagnostics


def malformed(error: Malformed | OSError) -> Malformed:
    return (
        Malformed(message=str(error)) if isinstance(error, OSError) else error
    )


def project_overlay(
    context: Context,
    *,
    config: str | None,
    overlays: OrderedMapping[Path, str],
) -> Result[Overlay, Malformed]:
    project = context.project.absolute()
    match snapshot := context.snapshot:
        case Ok(found):
            repo = found.root.absolute()
        case _:
            return Err(Malformed(message=snapshot.error.message))
    if not project.is_relative_to(repo) or ".." in project.parts:
        return Err(
            Malformed(
                message="Failure overlap project is outside its repository"
            )
        )
    if any(
        not path.is_relative_to(project) or ".." in path.parts
        for path in overlays
    ):
        return Err(
            Malformed(message="Failure overlap source is outside its project")
        )
    selected = Path(normpath(project / config)) if config else None
    return Ok(
        Overlay(
            context=context,
            repo=repo,
            project=project,
            config=selected,
            sources=overlays,
        )
    )


def analyze_overlays(
    context: Context,
    *,
    pythonpath: str,
    config: str | None,
    overlays: OrderedMapping[Path, str],
) -> Effect[ProbeResults, Malformed, Scope]:
    if not overlays:
        empty: ProbeResults = FrozenOrderedDict()
        return settled(Ok(empty))
    match project_overlay(context, config=config, overlays=overlays):
        case Err(error):
            return settled(Err(error))
        case found:
            return (
                scratch_directory(
                    context.environment, prefix="failure-overlap-"
                )
                >> partial(analyzed, overlay=found.value, pythonpath=pythonpath)
            ).failing_as(malformed)
