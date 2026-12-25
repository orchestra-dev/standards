from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final, Never, final
lazy from collections.abc import Callable

from librarian.core.hermetic import (
    LOCALE,
    Isolation,
    ProcessProfile,
    RequiresExecution,
    process_limitation,
)
from librarian.shell.process_inputs import (
    PreparedInputs,
    ProcessGroup,
    ProcessInputs,
    process_group,
)
from std.capabilities import capability
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, do
from std.record import stateful
from std.result import Err, Ok
lazy from librarian.core.process_inputs import ProcessEvidence
lazy from std.collections import OrderedMapping, OrderedSet
lazy from std.effect import Effect

from checks.base.git_index import project
from checks.plan.declaration import SEPARATE_STREAMS, Finished, Invocation
from checks.plan.verdicts import FAILED
from checks.runtime.adapters import scratch_directory
from checks.runtime.process import kept, reported
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context, Tools


@final
class WorkingDirectory: ...


WORKSPACE: Final = capability(WorkingDirectory, Path)
ENVIRONMENT: Final = FrozenOrderedDict[str, str]((
    ("HOME", "/scratch/home"),
    ("TMPDIR", "/scratch"),
    ("PATH", "/tools"),
    ("LANG", LOCALE),
    ("LC_ALL", LOCALE),
    ("TZ", "UTC"),
))
REGULAR: Final = FrozenOrderedSet(("100644", "100755"))


def sources(
    context: Context,
    *,
    files: OrderedSet[PurePosixPath],
) -> FrozenOrderedDict[PurePosixPath, str]:
    match context.snapshot:
        case Ok(snapshot) if context.project == snapshot.root / snapshot.prefix:
            pass
        case _:
            return FrozenOrderedDict()
    prefix = PurePosixPath(snapshot.prefix)
    tracked = FrozenOrderedSet(
        entry.path.relative_to(prefix)
        for entry in snapshot.index
        if entry.stage == 0 and prefix in entry.path.parents
    )
    if files - tracked:
        return FrozenOrderedDict()
    selected = FrozenOrderedDict(
        (entry.path, entry.blob)
        for entry in project(snapshot)
        if entry.mode in REGULAR and entry.path in files
    )
    return selected if len(selected) == len(files) else FrozenOrderedDict()


@final
@stateful
class ToolProcess:
    captured: PreparedInputs
    probe: FrozenList[str]
    expected: bytes

    def command(self) -> FrozenList[str] | None:
        environment = self.captured.inputs.environment
        if any(
            environment.get(key) != value for key, value in ENVIRONMENT.items()
        ):
            return None
        return self.captured.command()


@final
@stateful
class PreparedProcess:
    invocation: Invocation
    isolation: Isolation
    limitation: RequiresExecution
    dependencies: ProcessEvidence | None = None

    def description(self) -> bytes:
        summary = f"process {self.isolation} | {self.limitation}\n"
        if self.dependencies is None:
            return summary.encode()
        files = len(self.dependencies.files)
        directories = len(self.dependencies.directories)
        fingerprint = self.dependencies.fingerprint()
        return f"{summary}process inputs {fingerprint} | {files} files, {directories} directories\n".encode()


@do
def prepared_process(
    tools: Tools,
    *,
    requested: ProcessProfile,
    host: Invocation,
    tool: ToolProcess | None,
) -> Steps[PreparedProcess, Never]:
    fresh = PreparedProcess(
        invocation=host,
        isolation=Isolation.HOST,
        limitation=process_limitation(requested, isolation=Isolation.HOST),
    )
    if (
        requested.isolation is not Isolation.NAMESPACES
        or tool is None
        or host.streams != SEPARATE_STREAMS
        or (command := tool.command()) is None
    ):
        return fresh
    probe = Invocation(
        argv=FrozenList((*command, *tool.probe)),
        cwd=host.cwd,
        env=tool.captured.inputs.environment,
    )
    found = yield from tools.run(probe)
    if found.status != 0 or found.stdout.strip() != tool.expected:
        return fresh
    dependencies = tool.captured.evidence
    return PreparedProcess(
        invocation=replace(
            probe,
            argv=FrozenList((*command, *tool.captured.inputs.arguments)),
            output=host.output,
        ),
        isolation=Isolation.NAMESPACES,
        limitation=process_limitation(
            requested, isolation=Isolation.NAMESPACES, dependencies=dependencies
        ),
        dependencies=dependencies,
    )


type RunGroup[T] = Callable[
    [OrderedMapping[str, ToolProcess]], Effect[T, Verdict]
]


@final
@stateful
class ProjectCommands:
    inputs: FrozenOrderedDict[str, ProcessInputs]
    probe: FrozenList[str]
    expected: bytes

    @do
    def captured(
        self,
        folder: Path | None,
    ) -> Steps[ProcessGroup | None, Never]:
        match (yield from process_group(self.inputs, folder=folder).merged()):
            case ProcessGroup() as group:
                return group
            case _:
                return None

    @do
    def run[T](
        self,
        context: Context,
        *,
        log: Path,
        execute: RunGroup[T],
    ) -> Steps[T, Verdict]:
        @do
        def inside(folder: Path) -> Steps[T, Verdict]:
            staged = yield from self.captured(folder / "inputs")
            if staged is None:
                fresh = yield from execute(FrozenOrderedDict())
                return fresh
            tools = FrozenOrderedDict(
                (
                    name,
                    ToolProcess(
                        captured=member,
                        probe=self.probe,
                        expected=self.expected,
                    ),
                )
                for name, member in staged.members.items()
            )
            done = yield from execute(tools)
            if not (yield from staged.intact()):
                yield from kept(
                    log,
                    text=b"private process inputs changed during execution\n",
                )
                yield from Err(FAILED)
            return done

        scratch = scratch_directory(
            context.environment, prefix="checks-inputs-"
        )
        during = WORKSPACE.built_by(scratch)
        isolated = during(WORKSPACE >> inside)
        reports = yield from (
            isolated.on(OSError) | execute(FrozenOrderedDict())
        )
        return reports


@final
@stateful
class ProcessResult:
    finished: Finished
    dependencies: ProcessEvidence | None = None


@final
@stateful
class ProjectProcess:
    context: Context
    host: Invocation
    log: Path
    output: Path
    requested: ProcessProfile

    @do
    def run(
        self,
        tool: ToolProcess | None,
    ) -> Steps[ProcessResult, Never]:
        tools = self.context.tools
        process = yield from prepared_process(
            tools,
            host=self.host,
            requested=self.requested,
            tool=tool,
        )
        yield from kept(self.log, text=process.description())
        done = yield from reported(
            tools,
            invocation=process.invocation,
            output=self.output,
            log=self.log,
        )
        return ProcessResult(finished=done, dependencies=process.dependencies)
