from functools import partial
from pathlib import Path, PurePosixPath
from re import fullmatch, search
from typing import Final, Never

import std.effect
from checks.plan.declaration import SeparateStreams
from checks.runtime.process import invoked
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.files import read
from std.result import Err, Ok
from std.schema import Malformed
from std.stream import each
lazy from checks.plan.declaration import Context

from standards_rust.languages import resolved, resolved_inputs
from standards_rust.rules.closure_blocks import candidates
lazy from standards_rust.languages.resolved import WorkspaceFields
lazy from standards_rust.rules.closure_blocks import Candidate
lazy from standards_rust.rules.resolved import Report

type Location = tuple[PurePosixPath, tuple[int, int]]
FALLBACK: Final = (
    Path(__file__).absolute().parent.parent / "config" / "rustfmt.toml"
)
NONE: Final = FrozenOrderedSet[Location]()


def workspace_edition(
    workspace: WorkspaceFields,
    *,
    root: Path,
    sources: OrderedSet[PurePosixPath],
) -> str | None:
    if workspace.get("workspace_root") != root:
        return None
    members = FrozenOrderedSet(workspace.get("workspace_members"))
    packages = FrozenList(
        p for p in workspace.get("packages") if p.get("id") in members
    )
    if (
        len(packages) != len(members)
        or not packages
        or any(not p.get("targets") for p in packages)
    ):
        return None
    targets = FrozenList(
        t for p in packages for t in p.get("targets", FrozenList())
    )
    if any(
        not t.get("src_path").is_relative_to(root)
        or ".." in t.get("src_path").parts
        or t.get("src_path").relative_to(root) not in sources
        for t in targets
    ):
        return None
    editions = FrozenOrderedSet(t.get("edition") for t in targets)
    if len(editions) != 1:
        return None
    edition = next(iter(editions))
    return edition if edition in {"2015", "2018", "2021", "2024"} else None


@std.effect.do
def configuration(
    context: Context,
) -> std.effect.Steps[Path | None, OSError]:
    match context.snapshot:
        case Err():
            return None
        case snapshot:
            configs = yield from resolved_inputs.formatter_configs(
                context, taken=snapshot.value
            )
    if len(configs) > 1:
        return None
    chosen = next(iter(configs), FALLBACK)
    if (configs and chosen.parent != context.project) or (
        yield from resolved.canonical(chosen)
    ) != chosen:
        return None
    content = yield from (chosen >> read(bytes))
    if not fullmatch(rb"\s*max_width\s*=\s*[1-9][0-9]*\s*", content):
        return None
    return chosen


@std.effect.do
def same_release(
    context: Context,
    *,
    cargo: OrderedSequence[str],
) -> std.effect.Steps[bool, Never]:
    pinned = yield from invoked(
        context, argv=resolved.rustup("rustfmt", "--version")
    )
    actual = yield from invoked(context, argv=(*cargo, "fmt", "--version"))
    if pinned.status or actual.status or pinned.stderr or actual.stderr:
        return False
    return (
        pinned.stdout == actual.stdout
        and pinned.stdout.startswith(b"rustfmt ")
        and f"({resolved.COMMIT[:10]} ".encode() in pinned.stdout
    )


@std.effect.do
def formatter(
    context: Context,
    *,
    sources: OrderedSet[PurePosixPath],
) -> std.effect.Steps[FrozenList[str] | None, OSError | Malformed]:
    if any(
        name in context.environment
        for name in ("RUSTFMT", "RUSTFMT_CONFIG_PATH", "RUSTFMT_LOG")
    ):
        return None
    config = yield from configuration(context)
    if config is None:
        return None
    cargo = yield from resolved.cargo_command(context)
    if (
        cargo == resolved.rustup("cargo")
        and context.pins.RUST != resolved.NIGHTLY
    ):
        return None
    workspace = yield from resolved_inputs.metadata(
        context, cargo=cargo, options=("--no-deps",)
    )
    edition = workspace_edition(
        workspace, root=context.project, sources=sources
    )
    if edition is None or not (yield from same_release(context, cargo=cargo)):
        return None
    return resolved.rustup(
        "rustfmt",
        "--edition",
        edition,
        "--config-path",
        config.as_posix(),
        "--emit",
        "stdout",
    )


@std.effect.do
def selected_files(
    context: Context,
    *,
    paths: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[FrozenList[PurePosixPath], OSError]:
    cargo = yield from resolved.cargo_command(context)
    config = yield from configuration(context)
    if config is None:
        return FrozenList()
    extra = ("--config-path", config.as_posix()) if config == FALLBACK else ()
    result = yield from invoked(
        context, argv=(*cargo, "fmt", "--", "--check", "--verbose", *extra)
    )
    if result.status or result.stderr:
        return FrozenList()
    formatted = FrozenOrderedSet(result.stdout.splitlines())
    return FrozenList(
        path
        for path in paths
        if f"Formatting {context.project / path}".encode() in formatted
    )


@std.effect.do
def restored(
    context: Context,
    *,
    command: OrderedSequence[str],
    source: bytes,
    expected: bytes,
) -> std.effect.Steps[bool, Never]:
    result = yield from invoked(
        context, argv=command, streams=SeparateStreams(stdin=source)
    )
    return (
        result.status == 0 and not result.stderr and result.stdout == expected
    )


@std.effect.do
def elided(
    case: Candidate,
    *,
    context: Context,
    command: OrderedSequence[str],
    expected: bytes,
) -> std.effect.Steps[tuple[int, int] | None, Never]:
    if (
        yield from restored(
            context, command=command, source=case.bare, expected=expected
        )
    ):
        return case.line, case.column
    return None


@std.effect.do
def in_file(
    path: PurePosixPath,
    *,
    context: Context,
    command: OrderedSequence[str],
    text: str,
) -> std.effect.Steps[FrozenOrderedSet[Location], OSError]:
    original = yield from ((context.project / path) >> read(bytes))
    if (
        yield from resolved.canonical(context.project / path)
    ) != context.project / path:
        return NONE
    if (
        original != text.encode()
        or b"\r" in original
        or original.startswith(b"\xef\xbb\xbf")
    ):
        return NONE
    eligible = yield from blocking.call(partial(candidates, original))
    if not eligible or not (
        yield from restored(
            context, command=command, source=original, expected=original
        )
    ):
        return NONE
    attempt = partial(
        elided, context=context, command=command, expected=original
    )
    results = yield from (Ok(eligible) >> each(attempt, at_once=1))
    return FrozenOrderedSet(
        (path, point) for point in results if point is not None
    )


def possible(path: PurePosixPath, *, text: str) -> bool:
    if path.suffix != ".rs" or path.is_absolute() or ".." in path.parts:
        return False
    return (
        search(r"\|\s*\{", text) is not None
        and "@generated" not in text
        and "automatically_generated" not in text
    )


@std.effect.do
def restorations(
    context: Context,
    *,
    texts: OrderedMapping[PurePosixPath, str],
    reports: OrderedSequence[Report],
    project: PurePosixPath,
) -> std.effect.Steps[FrozenOrderedSet[Location], Never]:
    if any("\n" in str(path) or "\r" in str(path) for path in texts):
        return NONE
    compiled = FrozenOrderedSet(
        path for report in reports for path in report.files
    )
    paths = FrozenList(
        path
        for path, text in texts.items()
        if project / path in compiled and possible(path, text=text)
    )
    if not paths:
        return NONE
    command = yield from (
        formatter(context, sources=FrozenOrderedSet(texts)) | Ok(None)
    )
    if command is None:
        return NONE
    selected = yield from (
        selected_files(context, paths=paths) | Ok(FrozenList[PurePosixPath]())
    )
    found = yield from std.effect.collected(
        (
            in_file(path, context=context, command=command, text=text)
            | Ok(NONE)
            for path, text in texts.items()
            if path in selected
        ),
        at_once=1,
    )
    return FrozenOrderedSet(point for group in found for point in group)
