from asyncio import to_thread
from functools import partial
from json import dumps
from pathlib import Path
from typing import Final, TypedDict, final
lazy from collections.abc import Mapping

from checks.plan.declaration import Context
from checks.runtime.process import invoked
from std.collections import FrozenOrderedSet
from std.decode import decoded_json
from std.effect import effect, scoped
from std.files import temp_directory
from std.record import record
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
    generalDiagnostics: list[Diagnostic]


def mapped(path: Path, *, repo: Path, scratch: Path) -> Path:
    return (
        scratch / path.relative_to(repo) if path.is_relative_to(repo) else path
    )


@final
@record
class Overlay:
    context: Context
    repo: Path
    project: Path
    config: Path | None
    sources: Mapping[Path, str]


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
    for path in links:
        (scratch / path.relative_to(overlay.repo)).symlink_to(path)


def settings(scratch: Path, *, overlay: Overlay) -> dict[str, JsonValue]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = overlay.config
    return {
        **(
            {}
            if config is None
            else {
                "extends": str(
                    mapped(config, repo=overlay.repo, scratch=scratch)
                ),
            }
        ),
        # The standard fallback config is generated outside the project and
        # points back to the original sources for CLI checks.
        **(
            {"extraPaths": [str(project / "src"), str(project)]}
            if config is not None
            and config.parent == Path(overlay.context.logs).absolute()
            else {}
        ),
        "ignore": [],
        "baselineFile": str(scratch / "unused-baseline.json"),
        **dict.fromkeys(DIAGNOSTICS, "error"),
    }


def reported(
    output: str, *, paths: Mapping[str, Path]
) -> Result[dict[Path, tuple[ProbeDiagnostic, ...]], Malformed]:
    decoded = decoded_json(output, Report)
    if isinstance(decoded, Err):
        return Err(decoded.error)
    found: dict[Path, list[ProbeDiagnostic]] = {
        path: [] for path in paths.values()
    }
    for item in decoded.value["generalDiagnostics"]:
        path = paths.get(item["file"])
        span = item.get("range")
        if path is not None and span is not None:
            found[path].append(
                ProbeDiagnostic(
                    line=span["start"]["line"],
                    code=item.get("rule", ""),
                    message=item["message"],
                )
            )
    return Ok({path: tuple(items) for path, items in found.items()})


@effect
async def analyzed(
    scratch: Path, *, overlay: Overlay, pythonpath: str
) -> Result[dict[Path, tuple[ProbeDiagnostic, ...]], Malformed | OSError]:
    project = mapped(overlay.project, repo=overlay.repo, scratch=scratch)
    config = project / ".standards-failure-overlap.json"
    try:
        await staged(scratch, overlay=overlay)
        with config.open("x", encoding="utf-8") as written:
            _ = written.write(dumps(settings(scratch, overlay=overlay)))
    except OSError as err:
        return Err(err)
    paths = {
        str(mapped(path, repo=overlay.repo, scratch=scratch)): path
        for path in overlay.sources
    }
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


def analyze_overlays(
    context: Context,
    *,
    pythonpath: str,
    config: str | None,
    overlays: Mapping[Path, str],
) -> Result[dict[Path, tuple[ProbeDiagnostic, ...]], Malformed]:
    if not overlays:
        return Ok({})
    project = Path(context.project).absolute()
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return Err(Malformed(message=snapshot.error.message))
    repo = Path(snapshot.value.root).absolute()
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
    selected = project / config if config else None
    if selected is not None and ".." in selected.parts:
        selected = selected.resolve()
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
    return outcome.failing_as(
        lambda error: (
            error
            if isinstance(error, Malformed)
            else Malformed(message=str(error))
        ),
    )
