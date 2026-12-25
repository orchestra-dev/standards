from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Never, final

from librarian.core.hermetic import (
    LOCALE,
    Isolation,
    ProcessProfile,
    RequiresExecution,
    process_limitation,
)
from librarian.core.process_inputs import ProcessEvidence
from librarian.shell.process_inputs import (
    PreparedInputs,
    ProcessInputs,
    process_inputs,
)
from std.capabilities import capability
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, do
from std.record import stateful
from std.result import Ok
lazy from std.collections import OrderedSet

from checks.base.git_index import project
from checks.plan.declaration import SEPARATE_STREAMS, Finished, Invocation
from checks.runtime.adapters import scratch_directory
from checks.runtime.process import kept, reported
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


@final
@stateful
class ProjectCommand:
    inputs: ProcessInputs
    probe: FrozenList[str]
    expected: bytes

    @do
    def captured(
        self,
        folder: Path | None,
    ) -> Steps[PreparedInputs | None, Never]:
        match (yield from process_inputs(self.inputs, folder=folder).merged()):
            case PreparedInputs() as captured:
                return captured
            case _:
                return None

    def tool(self, captured: PreparedInputs) -> ToolProcess:
        return ToolProcess(
            captured=captured,
            probe=self.probe,
            expected=self.expected,
        )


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
    def _execute(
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

    @do
    def _inside(
        self,
        folder: Path,
        *,
        command: ProjectCommand,
    ) -> Steps[ProcessResult | None, Never]:
        captured = yield from command.captured(folder / "inputs")
        if captured is None:
            return None
        done = yield from self._execute(command.tool(captured))
        if done.dependencies is not None and not (yield from captured.intact()):
            yield from kept(
                self.log,
                text=b"private process inputs changed during execution\n",
            )
            return ProcessResult(finished=Finished(status=-1))
        return done

    @do
    def run(
        self,
        *,
        command: ProjectCommand | None,
    ) -> Steps[ProcessResult, Never]:
        if command is not None:
            work = partial(self._inside, command=command)
            during = WORKSPACE.built_by(
                scratch_directory(
                    self.context.environment, prefix="checks-inputs-"
                )
            )
            match (yield from during(WORKSPACE >> work).merged()):
                case ProcessResult() as done:
                    return done
                case _:
                    pass
        fresh = yield from self._execute(None)
        return fresh
