from asyncio import to_thread
from functools import partial
from os.path import normpath
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterator

import std.result
from checks.plan.declaration import Context
from checks.runtime.process import invoked
from std.codec import Json, JsonValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    grouped,
)
from std.effect import Effect, Scope, catching, effect, settled
from std.files import temp_directory
from std.record import record, stateful
from std.result import Err, Ok, Result
from std.schema import Malformed

from standards_python.languages.tool_reports import Diagnostic, TypeReport
from standards_python.rules.failure_probes import ProbeDiagnostic

TYPE_INPUTS: Final = FrozenOrderedSet((
    ".py",
    ".pyi",
    ".toml",
    ".json",
    ".jsonc",
))
DIAGNOSTICS: Final = FrozenOrderedSet((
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
))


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
    tracked = FrozenOrderedSet(
        overlay.repo / entry.path
        for entry in snapshot.index
        if entry.path.suffix in TYPE_INPUTS or entry.path.name == "py.typed"
    )
    config = overlay.config
    return (
        tracked | FrozenOrderedSet((config,))
        if config is not None and config.is_relative_to(overlay.repo)
        else tracked
    )


async def staged(scratch: Path, *, overlay: Overlay) -> None:
    links = input_paths(overlay) - FrozenOrderedSet(overlay.sources)
    for parent in FrozenOrderedSet(
        (scratch / path.relative_to(overlay.repo)).parent
        for path in (*links, *overlay.sources)
    ):
        await to_thread(parent.mkdir, parents=True, exist_ok=True)
    for path, text in overlay.sources.items():
        target = scratch / path.relative_to(overlay.repo)
        with target.open("x", encoding="utf-8") as written:
            _ = written.write(text)
    for linked in links:
        (scratch / linked.relative_to(overlay.repo)).symlink_to(linked)


def settings(
    scratch: Path,
    *,
    overlay: Overlay,
) -> FrozenOrderedDict[str, JsonValue]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = overlay.config
    base = FrozenOrderedDict[str, JsonValue]((
        ("ignore", FrozenList[str]()),
        ("baselineFile", str(scratch / "unused-baseline.json")),
        *((rule, "error") for rule in DIAGNOSTICS),
    ))
    if config is None:
        return base
    merged = base | FrozenOrderedDict((
        ("extends", str(mapped(config, repo=overlay.repo, scratch=scratch))),
    ))
    return (
        merged
        | FrozenOrderedDict((
            ("extraPaths", (str(project / "src"), str(project))),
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
        match paths.get(Path(item.get("file"))), item.get("range"):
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
        indexed = grouped(
            positioned(decoded.get("generalDiagnostics"), paths=paths),
            by=location,
        )
        return FrozenOrderedDict(
            (
                path,
                FrozenList(item.diagnostic for item in indexed.get(path, ())),
            )
            for path in paths.values()
        )

    report = yield from Json(TypeReport).parse(output)
    return probes(report)


@catching(OSError)
async def analyzed(
    scratch: Path,
    *,
    overlay: Overlay,
    pythonpath: str,
) -> Result[ProbeResults, Malformed]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = project / ".standards-failure-overlap.json"
    rendered = Json.render(settings(scratch, overlay=overlay))
    return await (
        settled(rendered)
        >> partial(
            overlay_report,
            config=config,
            scratch=scratch,
            overlay=overlay,
            pythonpath=pythonpath,
        )
    )


@effect
async def overlay_report(
    rendered: str,
    *,
    config: Path,
    scratch: Path,
    overlay: Overlay,
    pythonpath: str,
) -> Result[ProbeResults, Malformed]:
    project = config.parent
    await staged(scratch, overlay=overlay)
    with config.open("x", encoding="utf-8") as written:
        _ = written.write(rendered)
    paths = FrozenOrderedDict(
        (mapped(path, repo=overlay.repo, scratch=scratch), path)
        for path in overlay.sources
    )
    finished = await to_thread(
        invoked,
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
        return Err(
            Malformed(
                message=(
                    f"basedpyright overlay exited {finished.status}:"
                    f" {finished.stderr.decode(errors='replace').strip()}"
                )
            )
        )
    return reported(finished.stdout.decode(errors="replace"), paths=paths)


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
        return settled(Ok(FrozenOrderedDict()))
    match project_overlay(context, config=config, overlays=overlays):
        case Err(error):
            return settled(Err(error))
        case found:
            return (
                temp_directory(prefix="failure-overlap-")
                >> partial(analyzed, overlay=found.value, pythonpath=pythonpath)
            ).failing_as(malformed)
