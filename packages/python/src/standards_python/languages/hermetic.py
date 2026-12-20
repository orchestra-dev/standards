from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from importlib.resources import files
from os import pathsep
from pathlib import Path
from typing import Final, assert_never, final
lazy from collections.abc import Iterable

import std.files
import std.result
from checks.base.values import Failed, Reason, Verdict
from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    MergedStreams,
    ProgramLookup,
)
from checks.runtime.adapters import offload
from checks.runtime.process import invoked, kept
from librarian.core.hermetic import (
    HERMETIC_PLUGIN,
    EnvironmentFailed,
    PreparationFailure,
)
from librarian.core.indexers import SCIP_PYTHON
from librarian.shell.infrastructure.index import indexer_cache
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.effect import Effect, Scope, Steps, do, settled
from std.files import temp_directory
from std.record import stateful
from std.result import Ok
lazy from checks.base.pins import PinName
lazy from checks.plan.declaration import Context, OutputStreams
lazy from librarian.core.hermetic import TreeRun
lazy from std.effect import Ending

from standards_python.languages.coverage_context import HYPOTHESIS_PLUGIN
from standards_python.languages.sourced import pyproject_loaded
from standards_python.rules.pyproject import TEST_SUPPORT, FixtureTool

HYPOTHESIS: Final = FrozenList(("-q", "-p", "standards_hypothesis_runner"))
NO_ENVIRONMENT: Final = FrozenOrderedDict[str, str]()
FIND_STD: Final = "from importlib.util import find_spec; raise SystemExit(find_spec('std') is None)"
PROGRAMS: Final = FrozenOrderedDict[FixtureTool, FrozenList[str]]((
    ("UV", FrozenList(("uv", "uvx"))),
    ("NODE", FrozenList(("node", "npm", "npx"))),
    ("SCC", FrozenList(("scc",))),
    (
        "RUST",
        FrozenList((
            "rustup",
            "cargo",
            "rustc",
            "rustdoc",
            "cargo-clippy",
            "clippy-driver",
            "rust-analyzer",
        )),
    ),
))


@final
@stateful
class PythonTree:
    context: Context
    run: TreeRun
    checkout: Path
    dependencies: FrozenList[Path] = FrozenList()

    @property
    def project(self) -> Path:
        return Path(self.run.root) / self.context.project.relative_to(
            self.checkout
        )

    @property
    def python(self) -> str:
        return next(iter(self.run.command))

    def source(self, path: Path) -> Path:
        match self.context.snapshot:
            case Ok(snapshot) if path.is_relative_to(self.checkout):
                relative = path.relative_to(self.checkout)
                if any(
                    entry.path.is_relative_to(relative)
                    for entry in snapshot.index
                ):
                    return Path(self.run.root) / relative
            case _:
                pass
        return path

    def reported(self, text: bytes) -> bytes:
        return text.replace(
            f"{self.run.root}/".encode(), f"{self.checkout}/".encode()
        )

    def called(
        self,
        argv: Iterable[str],
        *,
        paths: Iterable[Path] = (),
        env: OrderedMapping[str, str] = NO_ENVIRONMENT,
        streams: OutputStreams = SEPARATE_STREAMS,
    ) -> Finished:
        environment = self.context.test_environment | self.run.environment | env
        pythonpath = pathsep.join(
            filter(
                None,
                (
                    environment.get("PYTHONPATH"),
                    *map(str, self.dependencies),
                    *(str(self.source(path)) for path in paths),
                ),
            )
        )
        supplied = (
            environment | FrozenOrderedDict.of({"PYTHONPATH": pythonpath})
            if pythonpath
            else environment
        )
        done = self.context.tools.run(
            Invocation(
                argv=FrozenList(argv),
                cwd=self.project.as_posix(),
                env=supplied,
                streams=streams,
            )
        )
        return replace(
            done,
            stdout=self.reported(done.stdout),
            stderr=self.reported(done.stderr),
        )

    def pytest(
        self,
        arguments: Iterable[str],
        *,
        log: Path | None = None,
        paths: Iterable[Path] = (),
        env: OrderedMapping[str, str] = NO_ENVIRONMENT,
    ) -> Finished:
        done = self.called(
            (
                *self.run.command,
                *HYPOTHESIS,
                f"--rootdir={self.project}",
                *arguments,
            ),
            paths=(Path(HYPOTHESIS_PLUGIN).parent, *paths),
            env=env,
            streams=MergedStreams() if log is not None else SEPARATE_STREAMS,
        )
        if log is not None:
            kept(log, text=done.stdout)
        return done


def preparation_problem(failure: EnvironmentFailed) -> str:
    match failure.reason:
        case PreparationFailure.SYNC:
            return f"`{' '.join(failure.command)}` failed"
        case PreparationFailure.FILES_CHANGED:
            return "the prepared files differ from the tracked snapshot"
        case PreparationFailure.INTERPRETER_CHANGED:
            return (
                "the prepared interpreter differs from the pinned interpreter"
            )
        case PreparationFailure.DEPENDENCIES_CHANGED:
            return "the installed dependencies differ from the snapshot"
        case _:
            assert_never(failure.reason)


def refused(failure: EnvironmentFailed | None = None) -> Verdict:
    reason = (
        f"could not prepare librarian's test tree: {preparation_problem(failure)}"
        if failure is not None
        else "librarian's test tree requires a Git checkout"
    )
    return Verdict(status=Failed(reason=Reason(text=reason)))


def failed_start() -> Verdict:
    return Verdict(
        status=Failed(
            reason=Reason(
                text="could not start Python in librarian's test tree"
            )
        )
    )


@do
def with_plugin_dependencies(
    tree: PythonTree,
) -> Steps[PythonTree, OSError, Scope]:
    if HERMETIC_PLUGIN not in tree.run.command:
        return tree
    probe = yield from offload(
        partial(tree.called, (tree.python, "-c", FIND_STD))
    )
    if probe.status != 1:
        return tree
    match tree.run.environment:
        case {"TMPDIR": temp}:
            pass
        case _:
            missing = "TMPDIR"
            raise KeyError(missing)
    folder = yield from temp_directory(
        prefix="librarian-plugin.", inside=Path(temp)
    )
    yield from offload(
        std.result.catching(OSError)(
            partial(
                (folder / "std").symlink_to,
                str(files("std")),
                target_is_directory=True,
            )
        )
    )
    return replace(tree, dependencies=FrozenList((folder,)))


def uses_testkit(project: Path) -> bool:
    match pyproject_loaded(project):
        case Ok(manifest):
            return manifest.name == TEST_SUPPORT or any(
                TEST_SUPPORT in dependencies
                for dependencies in manifest.dependency_groups.values()
            )
        case _:
            return False


def fixture_tools(project: Path) -> FrozenOrderedSet[FixtureTool]:
    match pyproject_loaded(project):
        case Ok(manifest):
            return manifest.tools.test_tools
        case _:
            return FrozenOrderedSet()


def tool_pins(project: Path) -> FrozenList[PinName]:
    return FrozenList((
        "UV",
        *(tool for tool in fixture_tools(project) if tool != "UV"),
    ))


@do
def link_programs(
    tree: PythonTree,
    folder: Path,
    *,
    programs: Iterable[str],
) -> Steps[Verdict | None, OSError]:
    context = tree.context
    for name in programs:
        target = yield from offload(
            partial(
                context.tools.locate,
                ProgramLookup(program=name, environment=context.environment),
            )
        )
        if target is None:
            return Verdict(
                status=Failed(
                    reason=Reason(
                        text=f"the declared test tools require {name} on PATH"
                    )
                )
            )
        yield from offload(
            std.result.catching(OSError)(
                partial((folder / name).symlink_to, target)
            )
        )
    return None


@do
def link_directory(target: Path, *, source: Path) -> Steps[None, OSError]:
    yield from target.parent >> std.files.ensured_directory
    yield from offload(
        std.result.catching(OSError)(
            partial(target.symlink_to, source, target_is_directory=True)
        )
    )


@do
def link_scip(tree: PythonTree) -> Steps[None, OSError]:
    relative = Path(SCIP_PYTHON.name) / SCIP_PYTHON.version
    source = indexer_cache(tree.context.environment) / relative
    if (
        yield from std.files.file_kind(source).merged()
    ) is not std.files.FileKind.DIRECTORY:
        return None
    match tree.run.environment:
        case {"HOME": home}:
            cache = FrozenOrderedDict.of({
                "XDG_CACHE_HOME": str(Path(home) / ".cache")
            })
        case _:
            missing = "HOME"
            raise KeyError(missing)
    yield from link_directory(indexer_cache(cache) / relative, source=source)
    return None


@do
def link_compiler(
    context: Context,
    *,
    home: Path,
) -> Steps[Verdict | None, OSError]:
    pin = context.pins.RUST
    found = yield from offload(
        partial(
            invoked,
            context,
            argv=("rustup", "which", "--toolchain", pin, "rustc"),
        )
    )
    if found.status or not found.stdout.strip():
        return Verdict(
            status=Failed(
                reason=Reason(
                    text=f"the test toolchain {pin} is unavailable",
                    fix=context.pins.installs.get(
                        "RUST", "install the pinned Rust toolchain"
                    ).format(pin),
                )
            )
        )
    source = Path(found.stdout.decode().strip()).parent.parent
    target = home / ".rustup" / "toolchains" / source.name
    yield from link_directory(target, source=source)
    return None


@do
def with_fixture_tools(
    tree: PythonTree,
) -> Steps[PythonTree | Verdict, OSError, Scope]:
    tools = yield from offload(partial(fixture_tools, tree.project))
    if not tools:
        return tree
    environment = tree.run.environment
    match environment:
        case {"TMPDIR": temp, "HOME": home, "PATH": search}:
            pass
        case _:
            return refused()
    folder = yield from temp_directory(
        prefix="fixture-tools.", inside=Path(temp)
    )
    programs = FrozenOrderedSet(
        name for pin in tools for name in PROGRAMS.get(pin, ())
    )
    failed = yield from link_programs(tree, folder, programs=programs)
    if failed is not None:
        return failed
    if (yield from offload(partial(uses_testkit, tree.project))):
        yield from link_scip(tree)
    search_path = environment | FrozenOrderedDict.of({
        "PATH": f"{folder}{pathsep}{search}"
    })
    if "RUST" in tools:
        unavailable = yield from link_compiler(tree.context, home=Path(home))
        if unavailable is not None:
            return unavailable
    supplied = (
        search_path
        | FrozenOrderedDict.of({"RUSTUP_TOOLCHAIN": tree.context.pins.RUST})
        if "RUST" in tools
        else search_path
    )
    return replace(tree, run=replace(tree.run, environment=supplied))


@do
def outside_git(tree: TreeRun) -> Steps[TreeRun, OSError, Scope]:
    temp = tree.environment.get("TMPDIR")
    if temp is None or not Path(temp).is_relative_to(tree.root.parent / "runs"):
        return tree
    scratch = yield from temp_directory(
        prefix="standards-python-", inside=Path("/") / "tmp"
    )
    environment = tree.environment | FrozenOrderedDict.of({
        "TMPDIR": str(scratch)
    })
    return replace(tree, environment=environment)


@do
def with_hypothesis_storage(tree: TreeRun) -> Steps[TreeRun, OSError, Scope]:
    temp = tree.environment.get("TMPDIR")
    scratch = yield from temp_directory(
        prefix="standards-hypothesis-", inside=Path(temp) if temp else None
    )
    environment = tree.environment | FrozenOrderedDict.of({
        "STANDARDS_HYPOTHESIS_HOME": str(scratch)
    })
    return replace(tree, environment=environment)


def released(lease: ExitStack, _: Ending) -> Effect[None]:
    return offload(lease.close)


@do
def opened(context: Context) -> Steps[PythonTree | Verdict, OSError, Scope]:
    match (context.open_tree, context.snapshot):
        case (open_tree, Ok(snapshot)) if (
            open_tree is not None
            and context.project.is_relative_to(snapshot.root)
        ):
            pass
        case _:
            return refused()
    lease = yield from settled(Ok(ExitStack())).released(by=released)
    match borrowed := (
        yield from offload(
            std.result.catching(OSError)(
                partial(lease.enter_context, open_tree())
            )
        )
    ):
        case EnvironmentFailed():
            return refused(borrowed)
        case tree:
            placed = yield from outside_git(tree) >> with_hypothesis_storage
    loaded = yield from with_plugin_dependencies(
        PythonTree(context=context, run=placed, checkout=snapshot.root)
    )
    ready = yield from with_fixture_tools(loaded)
    return ready
