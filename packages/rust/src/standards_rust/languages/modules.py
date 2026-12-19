import sys
from argparse import ArgumentParser
from asyncio import to_thread
from pathlib import Path, PurePosixPath
from typing import Final, assert_never, final
lazy from collections.abc import Iterator

from checks.base.git_index import project, tracked
from checks.languages.judging import readable_texts
from checks.runtime.git import worktree
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import effect
from std.result import Err, Ok, Result, catching
from std.runtime import run
lazy from checks.base.comments import Source
lazy from checks.base.git_index import Snapshot
lazy from std.collections import OrderedSequence

from standards_rust.languages.manifests import read_payload
from standards_rust.rules.module_analysis import Restricted, analyze_modules
from standards_rust.rules.rust_paths import RustPath
from standards_rust.rules.sources import rust_source
lazy from standards_rust.rules.cargo import MetadataPayload
lazy from standards_rust.rules.module_analysis import (
    Flattening,
    Forwarding,
    ModuleReport,
)

MIN_CHILDREN: Final = 2
EXCLUDED_FOLDERS: Final = FrozenOrderedSet(("tests", "prototype", "prototypes"))


def source_file(path: PurePosixPath) -> bool:
    return (
        path.suffix == ".rs"
        and "src" in path.parts[:-1]
        and not any(folder in EXCLUDED_FOLDERS for folder in path.parts[:-1])
        and path.name != "tests.rs"
        and not path.name.endswith("_tests.rs")
    )


def roots_of(
    root: Path,
    metadata: MetadataPayload,
) -> FrozenList[PurePosixPath]:
    base = PurePosixPath(root.as_posix())
    return FrozenList(
        sorted(
            FrozenOrderedSet(
                target.src_path.relative_to(base)
                for package in metadata.packages
                for target in package.targets
                if target.src_path.is_relative_to(base)
                and source_file(target.src_path.relative_to(base))
            )
        )
    )


@catching(OSError, ValueError)
def report_modules(root: Path) -> ModuleReport:
    match snapshot_result := worktree(root):
        case Err(error):
            raise ValueError(error.message)
        case Ok(snapshot):
            pass
        case _:
            assert_never(snapshot_result)
    match manifest_result := read_payload(root, target=None):
        case Err(error):
            raise ValueError(str(error))
        case Ok(metadata):
            pass
        case _:
            assert_never(manifest_result)
    sources = FrozenOrderedDict(tracked_sources(root, snapshot=snapshot))
    return analyze_modules(sources, roots=roots_of(root, metadata))


def tracked_sources(
    root: Path,
    *,
    snapshot: Snapshot,
) -> Iterator[tuple[PurePosixPath, Source]]:
    paths = FrozenList(
        entry.path
        for entry in project(tracked(snapshot))
        if entry.mode in {"100644", "100755"} and source_file(entry.path)
    )
    match texts_result := readable_texts(root, paths=paths):
        case Err(error):
            raise ValueError(error.message)
        case Ok(texts):
            return ((path, rust_source(text)) for path, text in texts.items())
        case _:
            assert_never(texts_result)


def flattening_line(finding: Flattening) -> str:
    return " ".join((
        f"{finding.path}:{finding.line} [{finding.root}] {finding.module}",
        f"exports {finding.leaves} leaves ({finding.globs} unresolved globs)",
        f"from {len(finding.children)} children:",
        ", ".join(map(str, finding.children)),
    ))


def direct_access(finding: Forwarding) -> str:
    match finding.alternatives.direct:
        case RustPath() as path:
            return f"Direct path: {path}."
        case Restricted(owner=owner):
            return f"Direct path restricted by {owner}."
        case _:
            return "Direct path unverified."


def forwarding_line(finding: Forwarding) -> str:
    return " ".join((
        f"{finding.path}:{finding.line} [{finding.root}] {finding.consumer}",
        f"forwards {finding.target} ({finding.visibility}).",
        f"Parent path: {finding.alternatives.parent or 'unverified'}.",
        direct_access(finding),
    ))


def report_text(report: ModuleReport, *, min_children: int) -> str:
    lines = FrozenList((
        f"Scanned {report.files} tracked Rust source files.",
        *(
            flattening_line(finding)
            for finding in report.flattening
            if len(finding.children) >= min_children
        ),
        *map(forwarding_line, report.forwarders),
        *(f"{file}: incomplete parse" for file in report.partial_files),
        *(f"{file}: module path unverified" for file in report.unmapped_files),
    ))
    return "\n".join(lines)


@final
class Options:
    project: Path = Path()
    min_children: int = MIN_CHILDREN


def main(arguments: OrderedSequence[str]) -> int:
    parser = ArgumentParser(prog="python -m standards_rust modules")
    _ = parser.add_argument("project", type=Path)
    _ = parser.add_argument("--min-children", type=int, default=MIN_CHILDREN)
    options = parser.parse_args(arguments, namespace=Options())
    if options.min_children < MIN_CHILDREN:
        parser.error("--min-children must be at least 2")
    match outcome := run(project_report(options.project), core_limit=1):
        case Err(error):
            _ = sys.stderr.write(f"{error}\n")
            return 2
        case Ok(report):
            _ = sys.stdout.write(
                f"{report_text(report, min_children=options.min_children)}\n"
            )
            return 0
        case _:
            assert_never(outcome)


@effect
async def project_report(
    folder: Path,
) -> Result[ModuleReport, OSError | ValueError]:
    match location := await to_thread(catching(OSError)(folder.resolve)):
        case Err(error):
            return Err(error)
        case Ok(root):
            return await to_thread(report_modules, root)
        case _:
            assert_never(location)
