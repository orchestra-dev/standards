from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Final, Never, final
lazy from collections.abc import Callable

import std.files
from librarian.core.digests import blob_id
from librarian.core.hermetic import (
    LOCALE,
    Isolation,
    ProcessProfile,
    RequiresExecution,
    process_limitation,
)
from std.capabilities import capability
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, collected, do
from std.record import record, stateful
from std.result import Ok
lazy from librarian.shell.isolation import Namespace
lazy from std.collections import OrderedMapping, OrderedSet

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


@do
def _projected(
    path: PurePosixPath,
    *,
    root: Path,
    folder: Path,
    expected: OrderedMapping[PurePosixPath, str],
) -> Steps[PurePosixPath | None, OSError]:
    digest = expected.get(path)
    if (
        digest is None
        or path.is_absolute()
        or ".." in path.parts
        or not path.parts
    ):
        return None
    source = root / path
    resolved = yield from (source >> std.files.resolved_path)
    if resolved != source:
        return None
    info = yield from (source >> std.files.file_stat(follow_symlinks=False))
    if not S_ISREG(info.st_mode):
        return None
    data = yield from (source >> std.files.read(bytes))
    if blob_id(data) != digest:
        return None
    destination = folder / path
    yield from (destination.parent >> std.files.ensured_directory)
    yield from (data >> std.files.write(bytes, mode="exclusive") >> destination)
    return path


def sources(
    context: Context,
    *,
    files: OrderedSet[PurePosixPath],
) -> OrderedMapping[PurePosixPath, str]:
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
    namespace: Namespace
    program: PurePosixPath
    arguments: FrozenList[str]
    probe: FrozenList[str]
    expected: bytes
    settings: FrozenOrderedDict[str, str] = FrozenOrderedDict()


@final
@record
class PreparedProcess:
    invocation: Invocation
    isolation: Isolation
    limitation: RequiresExecution

    def description(self) -> bytes:
        return f"process {self.isolation} | {self.limitation}\n".encode()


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
        or tool.program not in tool.namespace.readonly
        or any(key in ENVIRONMENT for key in tool.settings)
    ):
        return fresh
    prefix = tool.namespace.prefix()
    if prefix is None:
        return fresh
    command = (*prefix, str(tool.program))
    probe = Invocation(
        argv=FrozenList((*command, *tool.probe)),
        cwd=host.cwd,
        env=ENVIRONMENT | tool.settings,
    )
    found = yield from tools.run(probe)
    if found.status != 0 or found.stdout.strip() != tool.expected:
        return fresh
    return PreparedProcess(
        invocation=replace(
            probe,
            argv=FrozenList((*command, *tool.arguments)),
            output=host.output,
        ),
        isolation=Isolation.NAMESPACES,
        limitation=process_limitation(
            requested, isolation=Isolation.NAMESPACES
        ),
    )


@final
@stateful
class ProjectProcess:
    context: Context
    host: Invocation
    log: Path
    output: Path
    requested: ProcessProfile

    @do
    def _execute(self, tool: ToolProcess | None) -> Steps[Finished, Never]:
        tools = self.context.tools
        process = yield from prepared_process(
            tools, host=self.host, requested=self.requested, tool=tool
        )
        yield from kept(self.log, text=process.description())
        done = yield from reported(
            tools,
            invocation=process.invocation,
            output=self.output,
            log=self.log,
        )
        return done

    @do
    def _inside(
        self,
        folder: Path,
        *,
        inputs: OrderedMapping[PurePosixPath, str],
        command: Callable[[Path], ToolProcess],
    ) -> Steps[Finished | None, OSError]:
        project_file = partial(
            _projected,
            root=self.context.project,
            folder=folder,
            expected=inputs,
        )
        copied = yield from collected(map(project_file, inputs), at_once=1)
        if None in copied:
            return None
        done = yield from self._execute(command(folder))
        return done

    @do
    def run(
        self,
        *,
        inputs: OrderedMapping[PurePosixPath, str],
        command: Callable[[Path], ToolProcess] | None,
    ) -> Steps[Finished, Never]:
        if command is not None and inputs:
            work = partial(self._inside, inputs=inputs, command=command)
            during = WORKSPACE.built_by(
                scratch_directory(
                    self.context.environment, prefix="checks-inputs-"
                )
            )
            match (yield from during(WORKSPACE >> work).merged()):
                case Finished() as done:
                    return done
                case _:
                    pass
        fresh = yield from self._execute(None)
        return fresh
