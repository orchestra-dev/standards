from importlib.resources import files
from os import pathsep
from pathlib import Path
from typing import Final, Never, final
lazy from collections.abc import Iterable

import std.files
from checks.base.values import Failed, Reason, Verdict
from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    MergedStreams,
    ProgramLookup,
)
from checks.runtime.adapters import scratch_directory
from checks.runtime.process import invoked, kept
from librarian.core.hermetic import HERMETIC_PLUGIN, EnvironmentFailed
from librarian.core.indexers import SCIP_PYTHON
from librarian.shell.execution import indexer_directory
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.effect import Scope, Steps, do
from std.files import Log, temp_directory
from std.record import amend, stateful, to
from std.result import Ok, raised
from std.schema import Malformed
lazy from checks.base.pins import PinName
lazy from checks.plan.declaration import Context, OutputStreams
lazy from librarian.core.hermetic import TreeRun

from standards_python.languages.coverage_context import HYPOTHESIS_PLUGIN
from standards_python.languages.files import symlinked
from standards_python.languages.sourced import pyproject_loaded, pyproject_read
from standards_python.rules.pyproject import TEST_SUPPORT, FixtureTool
lazy from standards_python.rules.pyproject import Pyproject

HYPOTHESIS: Final = FrozenList("-q", "-p", "standards_hypothesis_runner")
NO_ENVIRONMENT: Final = FrozenOrderedDict[str, str]()
FIND_STD: Final = "from importlib.util import find_spec; raise SystemExit(find_spec('std') is None)"
PROGRAMS: Final = FrozenOrderedDict[FixtureTool, FrozenList[str]](
    ("UV", FrozenList("uv", "uvx")),
    ("NODE", FrozenList("node", "npm", "npx")),
    ("SCC", FrozenList("scc")),
    (
        "RUST",
        FrozenList(
            "rustup",
            "cargo",
            "rustc",
            "rustdoc",
            "cargo-clippy",
            "clippy-driver",
            "rust-analyzer",
        ),
    ),
)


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

    @do
    def called(
        self,
        argv: Iterable[str],
        *,
        paths: Iterable[Path] = (),
        env: OrderedMapping[str, str] = NO_ENVIRONMENT,
        streams: OutputStreams = SEPARATE_STREAMS,
    ) -> Steps[Finished, Never]:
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
        done = yield from self.context.tools.run(
            Invocation(
                argv=FrozenList.of(argv),
                cwd=self.project.as_posix(),
                env=supplied,
                streams=streams,
            )
        )
        return amend(
            done,
            to(
                Finished,
                stdout=self.reported(done.stdout),
                stderr=self.reported(done.stderr),
            ),
        )

    @do
    def pytest(
        self,
        arguments: Iterable[str],
        *,
        log: Path | None = None,
        paths: Iterable[Path] = (),
        env: OrderedMapping[str, str] = NO_ENVIRONMENT,
    ) -> Steps[Finished, Never]:
        done = yield from self.called(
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
            yield from kept(Log(log), text=done.stdout)
        return done


def refused(failure: EnvironmentFailed | None = None) -> Verdict:
    reason = (
        f"could not prepare librarian's test tree: {failure}"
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
    probe = yield from tree.called((tree.python, "-c", FIND_STD))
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
    package = str(files("std"))
    yield from link_directory(folder / "std", source=Path(package))
    return amend(tree, to(PythonTree, dependencies=FrozenList(folder)))


@blocking.step
def uses_testkit(project: Path) -> bool:
    match pyproject_loaded(project):
        case Ok(manifest):
            return manifest.name == TEST_SUPPORT or any(
                TEST_SUPPORT in dependencies
                for dependencies in manifest.dependency_groups.values()
            )
        case _:
            return False


def fixture_tools(
    manifest: Pyproject | Malformed,
) -> FrozenOrderedSet[FixtureTool]:
    match manifest:
        case Malformed():
            return FrozenOrderedSet()
        case _:
            return manifest.tools.test_tools


def tool_pins(project: Path) -> FrozenList[PinName]:
    manifest = raised(pyproject_loaded(project).merged())
    others: FrozenList[PinName] = FrozenList.of(
        tool for tool in fixture_tools(manifest) if tool != "UV"
    )
    return FrozenList("UV", *others)


@do
def link_programs(
    tree: PythonTree,
    folder: Path,
    *,
    programs: Iterable[str],
) -> Steps[Verdict | None, OSError]:
    context = tree.context
    locate = blocking.step(context.tools.locate)
    for name in programs:
        target = yield from (
            ProgramLookup(program=name, environment=context.environment)
            >> locate
        )
        if target is None:
            return Verdict(
                status=Failed(
                    reason=Reason(
                        text=f"the declared test tools require {name} on PATH"
                    )
                )
            )
        yield from (folder / name >> symlinked(target=target))
    return None


@do
def link_directory(target: Path, *, source: Path) -> Steps[None, OSError]:
    yield from target.parent >> std.files.ensured_directory
    yield from (target >> symlinked(target=source, target_is_directory=True))


@do
def link_scip(tree: PythonTree) -> Steps[None, OSError]:
    source = indexer_directory(
        SCIP_PYTHON, environment=tree.context.environment
    )
    if (
        yield from (source >> std.files.file_kind).merged()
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
    yield from link_directory(
        indexer_directory(SCIP_PYTHON, environment=cache), source=source
    )
    return None


@do
def link_compiler(
    context: Context,
    *,
    home: Path,
) -> Steps[Verdict | None, OSError]:
    pin = context.pins.RUST
    found = yield from invoked(
        context,
        argv=("rustup", "which", "--toolchain", pin, "rustc"),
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
    manifest = yield from (tree.project >> pyproject_read).merged()
    tools = fixture_tools(manifest)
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
    programs = FrozenOrderedSet.of(
        name for pin in tools for name in PROGRAMS.get(pin, ())
    )
    failed = yield from link_programs(tree, folder, programs=programs)
    if failed is not None:
        return failed
    if (yield from (tree.project >> uses_testkit)):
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
    return amend(
        tree,
        to(PythonTree, run=amend(tree.run, to(TreeRun, environment=supplied))),
    )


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
    return amend(tree, to(TreeRun, environment=environment))


@do
def with_hypothesis_storage(tree: TreeRun) -> Steps[TreeRun, OSError, Scope]:
    scratch = yield from scratch_directory(
        tree.environment, prefix="standards-hypothesis-"
    )
    environment = tree.environment | FrozenOrderedDict.of({
        "STANDARDS_HYPOTHESIS_HOME": str(scratch)
    })
    return amend(tree, to(TreeRun, environment=environment))


@do
def opened(context: Context) -> Steps[PythonTree | Verdict, OSError, Scope]:
    match context.test_tree, context.snapshot:
        case EnvironmentFailed() as failure, _:
            return refused(failure)
        case tree, Ok(snapshot) if (
            tree is not None and context.project.is_relative_to(snapshot.root)
        ):
            placed = yield from outside_git(tree) >> with_hypothesis_storage
        case _:
            return refused()
    loaded = yield from with_plugin_dependencies(
        PythonTree(context=context, run=placed, checkout=snapshot.root)
    )
    ready = yield from with_fixture_tools(loaded)
    return ready
