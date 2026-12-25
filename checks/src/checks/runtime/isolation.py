from dataclasses import replace
from enum import Enum, auto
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
from librarian.shell.isolation import LAUNCHER
from std import blocking
from std.capabilities import capability
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, do, effect
from std.record import record, stateful
from std.result import Ok, catching
lazy from librarian.shell.isolation import Namespace
lazy from std.collections import OrderedMapping, OrderedSet
lazy from std.effect import Effect
lazy from std.result import Result

from checks.base.git_index import project
from checks.base.native import LOADER
from checks.plan.declaration import (
    SEPARATE_STREAMS,
    Finished,
    Invocation,
    ProgramLookup,
)
from checks.runtime.adapters import scratch_directory
from checks.runtime.native import linked
from checks.runtime.process import kept, reported
lazy from checks.plan.declaration import Context, Tools


@final
@record
class WorkingDirectory:
    project: Path
    resources: Path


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
def regular_bytes(source: Path) -> Steps[bytes | None, OSError]:
    info = yield from (source >> std.files.file_stat(follow_symlinks=False))
    if not S_ISREG(info.st_mode):
        return None
    data = yield from (source >> std.files.read(bytes))
    return data


@effect
async def project_sources(
    root: Path,
    *,
    folder: Path,
    expected: OrderedMapping[PurePosixPath, str],
) -> Result[bool, OSError]:
    if not expected or any(
        path.is_absolute() or ".." in path.parts or not path.parts
        for path in expected
    ):
        return Ok(False)
    if await (root >> std.files.resolved_path) != Ok(root):
        return Ok(False)
    parents = FrozenOrderedSet(
        parent for path in expected for parent in reversed(path.parents)
    )
    mkdir = Path.mkdir
    read = Path.read_bytes
    create = partial(Path.open, mode="xb")

    def copy(path: PurePosixPath, *, digest: str) -> bool:
        source = root / path
        if (
            not source.info.is_file(follow_symlinks=False)
            or blob_id(data := read(source)) != digest
        ):
            return False
        with create(folder / path) as output:
            return output.write(data) == len(data)

    @catching(OSError)
    def batch() -> bool:
        if any(
            not (root / parent).info.is_dir(follow_symlinks=False)
            for parent in parents
        ):
            return False
        for parent in parents:
            mkdir(folder / parent)
        return all(
            copy(path, digest=digest) for path, digest in expected.items()
        )

    return await blocking.call(batch)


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


class Linkage(Enum):
    DECLARED = auto()
    GLIBC = auto()

    def available(self, tools: Tools) -> bool:
        required = (LAUNCHER, LOADER) if self is Linkage.GLIBC else (LAUNCHER,)
        return all(
            tools.locate(
                ProgramLookup(program=str(path), environment=ENVIRONMENT)
            )
            is not None
            for path in required
        )


@final
@stateful
class ToolProcess:
    namespace: Namespace
    program: PurePosixPath
    arguments: FrozenList[str]
    probe: FrozenList[str]
    expected: bytes
    linkage: Linkage = Linkage.DECLARED
    settings: FrozenOrderedDict[str, str] = FrozenOrderedDict()

    @do
    def command(self, tools: Tools) -> Steps[FrozenList[str] | None, Never]:
        binary = self.namespace.readonly.get(self.program)
        if binary is None or any(key in ENVIRONMENT for key in self.settings):
            return None
        if self.linkage is Linkage.GLIBC:
            namespace = yield from linked(
                self.namespace,
                binary=binary,
                tools=tools,
                environment=ENVIRONMENT,
            )
        else:
            namespace = self.namespace
        if namespace is None:
            return None
        prefix = namespace.prefix()
        return (
            FrozenList((*prefix, str(self.program)))
            if prefix is not None
            else None
        )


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
    ):
        return fresh
    command = yield from tool.command(tools)
    if command is None:
        return fresh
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


type ProjectCommand = Callable[
    [WorkingDirectory], Effect[ToolProcess | None, OSError]
]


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
        command: ProjectCommand,
    ) -> Steps[Finished | None, OSError]:
        private = WorkingDirectory(
            project=folder / "project", resources=folder / "resources"
        )
        copied = yield from project_sources(
            self.context.project, folder=private.project, expected=inputs
        )
        if not copied:
            return None
        tool = yield from command(private)
        if tool is None:
            return None
        done = yield from self._execute(tool)
        return done

    @do
    def run(
        self,
        *,
        inputs: OrderedMapping[PurePosixPath, str],
        command: ProjectCommand | None,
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
