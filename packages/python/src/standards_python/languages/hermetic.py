from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from importlib.resources import files
from os import pathsep
from pathlib import Path
from shutil import rmtree
from typing import Final, final
lazy from collections.abc import Generator, Iterable

from checks.base.values import Failed, Reason, Verdict
from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    MergedStreams,
    ProgramLookup,
)
from checks.runtime.process import invoked, kept
from librarian.core.hermetic import HERMETIC_PLUGIN, EnvironmentFailed
from librarian.core.indexers import SCIP_PYTHON
from librarian.shell.infrastructure.index import indexer_cache
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.effect import threaded
from std.files import allocate_directory
from std.record import stateful
from std.result import Ok, raised
from std.runtime import run
lazy from checks.base.pins import PinName
lazy from checks.plan.declaration import Context, OutputStreams
lazy from librarian.core.hermetic import TreeRun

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


def refused(failure: EnvironmentFailed | None = None) -> Verdict:
    reason = (
        f"could not prepare librarian's test tree with `{' '.join(failure.command)}`"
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


def with_plugin_dependencies(tree: PythonTree) -> PythonTree:
    if HERMETIC_PLUGIN not in tree.run.command:
        return tree
    probe = tree.called((tree.python, "-c", FIND_STD))
    if probe.status != 1:
        return tree
    match tree.run.environment:
        case {"TMPDIR": temp}:
            pass
        case _:
            missing = "TMPDIR"
            raise KeyError(missing)
    folder = raised(
        run(
            allocate_directory(
                prefix="librarian-plugin.",
                inside=temp,
            ),
            core_limit=1,
        )
    )
    _ = raised(
        run(
            threaded(
                partial(
                    (folder / "std").symlink_to,
                    str(files("std")),
                    target_is_directory=True,
                )
            ),
            core_limit=1,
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


def link_programs(
    tree: PythonTree,
    folder: Path,
    *,
    programs: Iterable[str],
) -> Verdict | None:
    context = tree.context
    for name in programs:
        target = context.tools.locate(
            ProgramLookup(program=name, environment=context.environment)
        )
        if target is None:
            return Verdict(
                status=Failed(
                    reason=Reason(
                        text=f"the declared test tools require {name} on PATH"
                    )
                )
            )
        _ = raised(
            run(
                threaded(partial((folder / name).symlink_to, target)),
                core_limit=1,
            )
        )
    return None


def link_scip(tree: PythonTree) -> None:
    package, _, version = SCIP_PYTHON.rpartition("@")
    relative = Path(package) / version
    source = indexer_cache(tree.context.environment) / relative
    if not run(threaded(source.is_dir), core_limit=1).value:
        return
    match tree.run.environment:
        case {"HOME": home}:
            cache = FrozenOrderedDict.of({
                "XDG_CACHE_HOME": str(Path(home) / ".cache")
            })
        case _:
            missing = "HOME"
            raise KeyError(missing)
    target = indexer_cache(cache) / relative
    _ = raised(
        run(
            threaded(partial(target.parent.mkdir, parents=True, exist_ok=True))
            >> threaded(
                partial(target.symlink_to, source, target_is_directory=True)
            ),
            core_limit=1,
        )
    )


def link_compiler(context: Context, *, home: Path) -> Verdict | None:
    pin = context.pins.RUST
    found = invoked(
        context, argv=("rustup", "which", "--toolchain", pin, "rustc")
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
    _ = raised(
        run(
            threaded(partial(target.parent.mkdir, parents=True, exist_ok=True))
            >> threaded(
                partial(target.symlink_to, source, target_is_directory=True)
            ),
            core_limit=1,
        )
    )
    return None


def with_fixture_tools(tree: PythonTree) -> PythonTree | Verdict:
    tools = fixture_tools(tree.project)
    if not tools:
        return tree
    environment = tree.run.environment
    match environment:
        case {"TMPDIR": temp, "HOME": home, "PATH": search}:
            pass
        case _:
            return refused()
    folder = raised(
        run(
            allocate_directory(prefix="fixture-tools.", inside=temp),
            core_limit=1,
        )
    )
    programs = FrozenOrderedSet(
        name for pin in tools for name in PROGRAMS.get(pin, ())
    )
    failed = link_programs(tree, folder, programs=programs)
    if failed is not None:
        return failed
    if uses_testkit(tree.project):
        link_scip(tree)
    search_path = environment | FrozenOrderedDict.of({
        "PATH": f"{folder}{pathsep}{search}"
    })
    if "RUST" in tools:
        unavailable = link_compiler(tree.context, home=Path(home))
        if unavailable is not None:
            return unavailable
    supplied = (
        search_path
        | FrozenOrderedDict.of({"RUSTUP_TOOLCHAIN": tree.context.pins.RUST})
        if "RUST" in tools
        else search_path
    )
    return replace(tree, run=replace(tree.run, environment=supplied))


@contextmanager
def outside_git(tree: TreeRun) -> Generator[TreeRun]:
    temp = tree.environment.get("TMPDIR")
    if temp is None or not Path(temp).is_relative_to(tree.root.parent / "runs"):
        yield tree
        return
    scratch = raised(
        run(
            allocate_directory(
                prefix="standards-python-", inside=Path("/") / "tmp"
            ),
            core_limit=1,
        )
    )
    try:
        environment = tree.environment | FrozenOrderedDict.of({
            "TMPDIR": str(scratch)
        })
        yield replace(tree, environment=environment)
    finally:
        _ = run(threaded(partial(rmtree, scratch)), core_limit=1)


@contextmanager
def opened(context: Context) -> Generator[PythonTree | Verdict]:
    match (context.open_tree, context.snapshot):
        case (open_tree, Ok(snapshot)) if (
            open_tree is not None
            and context.project.is_relative_to(snapshot.root)
        ):
            with open_tree() as tree:
                match tree:
                    case EnvironmentFailed():
                        yield refused(tree)
                        return
                    case _:
                        pass
                with outside_git(tree) as placed:
                    yield with_fixture_tools(
                        with_plugin_dependencies(
                            PythonTree(
                                context=context,
                                run=placed,
                                checkout=snapshot.root,
                            )
                        )
                    )
        case _:
            yield refused()
