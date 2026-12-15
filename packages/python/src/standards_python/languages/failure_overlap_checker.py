from asyncio import to_thread
from functools import partial
from os.path import normpath
from pathlib import Path
from typing import Final, TypedDict, final
lazy from collections.abc import Iterator

from checks.plan.declaration import Context
from checks.runtime.process import invoked
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    grouped,
)
from std.decode import decoded_json, encoded_json
from std.effect import catching, scoped
from std.files import temp_directory
from std.record import record, stateful
from std.result import Err, Ok, Result
from std.runtime import run
from std.schema import JsonValue, Malformed

from standards_python.languages.tool_reports import Diagnostic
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


class Report(TypedDict, extra_items=JsonValue):
    generalDiagnostics: FrozenList[Diagnostic]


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
    snapshot = overlay.context.snapshot
    if isinstance(snapshot, Err):
        return FrozenOrderedSet()
    tracked = FrozenOrderedSet(
        overlay.repo / entry.path
        for entry in snapshot.value.index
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
    # Create every parent before adding links so a write cannot follow a
    # project symlink, even when the checkout has a file/directory conflict.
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
    scratch: Path, *, overlay: Overlay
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
    # The generated fallback config's extra paths point into the real tree.
    return (
        merged
        | FrozenOrderedDict((
            ("extraPaths", (str(project / "src"), str(project))),
        ))
        if config.parent == Path(overlay.context.logs).absolute()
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
    paths: OrderedMapping[str, Path],
) -> Iterator[LocatedDiagnostic]:
    for item in diagnostics:
        match paths.get(item.get("file")), item.get("range"):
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


def reported(
    output: str, *, paths: OrderedMapping[str, Path]
) -> Result[ProbeResults, Malformed]:
    decoded = decoded_json(output, Report)
    if isinstance(decoded, Err):
        return Err(decoded.error)
    indexed = grouped(
        positioned(decoded.value.get("generalDiagnostics"), paths=paths),
        by=location,
    )
    return Ok(
        FrozenOrderedDict(
            (
                path,
                FrozenList(item.diagnostic for item in indexed.get(path, ())),
            )
            for path in paths.values()
        )
    )


@catching(OSError)
async def analyzed(
    scratch: Path, *, overlay: Overlay, pythonpath: str
) -> Result[ProbeResults, Malformed]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = project / ".standards-failure-overlap.json"
    rendered = encoded_json(
        settings(scratch, overlay=overlay),
        schema=FrozenOrderedDict[str, JsonValue],
    )
    if isinstance(rendered, Err):
        return Err(rendered.error)
    await staged(scratch, overlay=overlay)
    with config.open("x", encoding="utf-8") as written:
        _ = written.write(rendered.value)
    paths = FrozenOrderedDict(
        (str(mapped(path, repo=overlay.repo, scratch=scratch)), path)
        for path in overlay.sources
    )
    finished = invoked(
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
            *paths,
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


def analyze_overlays(
    context: Context,
    *,
    pythonpath: str,
    config: str | None,
    overlays: OrderedMapping[Path, str],
) -> Result[ProbeResults, Malformed]:
    if not overlays:
        return Ok(FrozenOrderedDict())
    project = Path(context.project).absolute()
    match snapshot := context.snapshot:
        case Ok(found):
            repo = Path(found.root).absolute()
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
    overlay = Overlay(
        context=context,
        repo=repo,
        project=project,
        config=selected,
        sources=overlays,
    )
    outcome = run(
        scoped(
            temp_directory(prefix="failure-overlap-")
            >> partial(analyzed, overlay=overlay, pythonpath=pythonpath)
        )
    )
    return outcome.failing_as(malformed)
