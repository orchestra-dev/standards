from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from importlib.resources import files
from os import pathsep
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Generator, Iterable

from checks.base.values import Failed, Reason, Verdict
from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    MergedStreams,
)
from checks.runtime.process import kept
from librarian.core.hermetic import HERMETIC_PLUGIN, EnvironmentFailed
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import threaded
from std.files import allocate_directory
from std.record import stateful
from std.result import Ok, raised
from std.runtime import run
lazy from checks.plan.declaration import Context, OutputStreams
lazy from librarian.core.hermetic import TreeRun

from standards_python.languages.coverage_context import HYPOTHESIS_PLUGIN

HYPOTHESIS: Final = FrozenList(("-q", "-p", "standards_hypothesis_runner"))
NO_ENVIRONMENT: Final = FrozenOrderedDict[str, str]()
FIND_STD: Final = "from importlib.util import find_spec; raise SystemExit(find_spec('std') is None)"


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
        return self.run.command[0]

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
        env: FrozenOrderedDict[str, str] = NO_ENVIRONMENT,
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
        env: FrozenOrderedDict[str, str] = NO_ENVIRONMENT,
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
    folder = raised(
        run(
            allocate_directory(
                prefix="librarian-plugin.",
                inside=tree.run.environment["TMPDIR"],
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


@contextmanager
def opened(context: Context) -> Generator[PythonTree | Verdict]:
    match (context.open_tree, context.snapshot):
        case (open_tree, Ok(snapshot)) if (
            open_tree is not None
            and context.project.is_relative_to(snapshot.root)
        ):
            with open_tree() as tree:
                yield (
                    refused(tree)
                    if isinstance(tree, EnvironmentFailed)
                    else with_plugin_dependencies(
                        PythonTree(
                            context=context, run=tree, checkout=snapshot.root
                        )
                    )
                )
        case _:
            yield refused()
