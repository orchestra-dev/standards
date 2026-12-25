from functools import partial
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
from shutil import copyfile
from stat import S_ISDIR
from typing import Final, Never, NotRequired, TypedDict, final
lazy from collections.abc import Iterable
lazy from pathlib import PurePath

import std.files
from librarian.core.digests import blob_id
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.shell.isolation import Namespace
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, do, effect
from std.record import record
from std.result import Err, Ok, catching
lazy from std.collections import OrderedSet
lazy from std.result import Result

from checks.base import ast_grep
from checks.base.exceptions import RULES
from checks.languages.judging import utf8
from checks.languages.tools import ast_grep_cli
from checks.plan.declaration import Finished, Invocation
from checks.plan.verdicts import FAILED
from checks.runtime.decoder import decode_yaml
from checks.runtime.isolation import (
    Linkage,
    ProjectProcess,
    ToolProcess,
    regular_bytes,
    sources,
)
from checks.runtime.process import kept, reported
from checks.runtime.runner import log_of
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context, Tools
lazy from checks.runtime.isolation import ProjectCommand, WorkingDirectory

EMPTY: Final = blob_id(b"")
INSPECT: Final = FrozenList(("--inspect=entity",))
WORK: Final = PurePosixPath("/work")
TOOL: Final = PurePosixPath("/tools/ast-grep")
RULES_ROOT: Final = PurePosixPath("/rules")
LINKAGE: Final = Linkage.GLIBC


class TestDirectory(TypedDict, closed=True):
    testDir: str


class RuleConfig(TypedDict, closed=True):
    ruleDirs: FrozenList[str]
    utilDirs: NotRequired[FrozenList[str]]
    testConfigs: NotRequired[FrozenList[TestDirectory]]
    languageGlobs: NotRequired[FrozenOrderedDict[str, FrozenList[str]]]


@catching(PackageNotFoundError, OSError)
def installed(version: str) -> Path | None:
    found = distribution("ast-grep-cli")
    if found.version != version:
        return None
    match FrozenList(
        path for path in found.files or () if path.name == TOOL.name
    ):
        case [binary]:
            located = found.locate_file(binary)
            return Path(str(located))
        case _:
            return None


def configuration(data: bytes) -> FrozenList[str] | None:
    match utf8(data):
        case Ok(text):
            pass
        case _:
            return None
    match decode_yaml(text, RuleConfig):
        case Ok({"ruleDirs": ["rules"]} as document):
            pass
        case _:
            return None
    match document.get("utilDirs", FrozenList[str]()):
        case []:
            return FrozenList(("rules",))
        case ["utils"]:
            return FrozenList(("rules", "utils"))
        case _:
            return None


@effect
async def copied_directory(
    source: Path,
    *,
    destination: Path,
    expected: OrderedSet[str] | None,
) -> Result[bool, OSError]:
    entries = source.iterdir
    placed = destination.iterdir
    copy = partial(copyfile, follow_symlinks=False)

    @catching(OSError)
    def batch() -> bool:
        files = FrozenList(entries())
        if (
            expected is not None
            and FrozenOrderedSet(file.stem for file in files) != expected
        ):
            return False
        for file in files:
            if file.suffix != ".yml" or not file.info.is_file(
                follow_symlinks=False
            ):
                return False
            _ = copy(file, destination / file.name)
        return all(
            file.info.is_file(follow_symlinks=False) for file in placed()
        )

    return await blocking.call(batch)


@do
def staged_config(
    config: Path,
    *,
    folder: Path,
) -> Steps[FrozenList[str] | None, OSError]:
    resolved = yield from (config >> std.files.resolved_path)
    if config.name not in ast_grep.CONFIGS or resolved != config:
        return None
    match (yield from regular_bytes(config)):
        case bytes() as data:
            pass
        case _:
            return None
    directories = configuration(data)
    if directories is None:
        return None
    yield from (folder >> std.files.ensured_directory)
    target = folder / config.name
    yield from (data >> std.files.write(bytes, mode="exclusive") >> target)
    return directories


@do
def staged_rules(
    config: Path,
    *,
    folder: Path,
    expected: OrderedSet[str],
) -> Steps[Path | None, OSError]:
    directories = yield from staged_config(config, folder=folder)
    if directories is None:
        return None
    for directory in directories:
        source = config.parent / directory
        info = yield from (source >> std.files.file_stat(follow_symlinks=False))
        if not S_ISDIR(info.st_mode):
            return None
        destination = folder / directory
        yield from (destination >> std.files.ensured_directory)
        copied = yield from copied_directory(
            source,
            destination=destination,
            expected=expected if directory == "rules" else None,
        )
        if not copied:
            return None
    return folder / config.name


@final
@record
class RuleScan:
    config: Path
    files: FrozenOrderedSet[PurePosixPath]
    selected: FrozenList[str]
    shipped: FrozenOrderedSet[str] | None

    def arguments(
        self,
        config: PurePath,
        *,
        inspect: Iterable[str],
    ) -> FrozenList[str]:
        return FrozenList((
            "scan",
            "--config",
            config.as_posix(),
            *self.selected,
            "--json=stream",
            "--include-metadata",
            *inspect,
            "--",
            *map(str, self.files),
        ))

    def host(
        self,
        context: Context,
        *,
        output: Path,
        inspect: Iterable[str],
    ) -> Invocation:
        arguments = self.arguments(self.config, inspect=inspect)
        return Invocation(
            argv=FrozenList((*ast_grep_cli(context), *arguments)),
            cwd=context.project.as_posix(),
            env=context.environment,
            output=str(output),
        )

    @do
    def tool(
        self,
        private: WorkingDirectory,
        *,
        binary: Path,
        expected: OrderedSet[str],
        version: str,
    ) -> Steps[ToolProcess | None, OSError]:
        copied = yield from staged_rules(
            self.config, folder=private.resources, expected=expected
        )
        if copied is None:
            return None
        config = RULES_ROOT / copied.name
        mounts = FrozenOrderedDict((
            (TOOL, PurePosixPath(binary)),
            (WORK, PurePosixPath(private.project)),
            (RULES_ROOT, PurePosixPath(private.resources)),
        ))
        arguments = self.arguments(config, inspect=INSPECT)
        return ToolProcess(
            namespace=Namespace(directory=WORK, readonly=mounts),
            program=TOOL,
            linkage=LINKAGE,
            arguments=arguments,
            probe=FrozenList(("--version",)),
            expected=f"ast-grep {version}".encode(),
        )

    @do
    def declared(
        self,
        version: str,
        *,
        tools: Tools,
    ) -> Steps[ProjectCommand | None, Never]:
        if self.shipped is None or not LINKAGE.available(tools):
            return None
        match (yield from blocking.call(partial(installed, version)).merged()):
            case Path() as binary:
                path = yield from (binary >> std.files.resolved_path).merged()
            case _:
                return None
        match path:
            case Path() as source:
                return partial(
                    self.tool,
                    binary=source,
                    expected=self.shipped,
                    version=version,
                )
            case _:
                return None


@do
def run_scan(
    context: Context,
    *,
    scan: RuleScan,
    output: Path,
) -> Steps[Finished, Verdict]:
    log = log_of(context, name=RULES)
    match context.process, scan.shipped:
        case ProcessProfile(
            isolation=Isolation.NAMESPACES
        ) as requested, FrozenOrderedSet() as shipped:
            pass
        case _:
            ordinary = scan.host(context, output=output, inspect=())
            unscoped = yield from reported(
                context.tools, invocation=ordinary, output=output, log=log
            )
            return unscoped
    job = ProjectProcess(
        context=context,
        host=scan.host(context, output=output, inspect=INSPECT),
        log=log,
        output=output,
        requested=requested,
    )
    inputs = sources(context, files=scan.files)
    command = yield from scan.declared(
        context.pins.AST_GREP, tools=context.tools
    )
    done = yield from job.run(inputs=inputs, command=command)
    if done.status == 1 and not done.stdout.strip():
        yield from Err(FAILED)
    if done.status not in {0, 1}:
        return done
    empty = FrozenOrderedSet(
        path for path, digest in inputs.items() if digest == EMPTY
    )
    inventory = ast_grep.Inventory(
        files=scan.files, empty=empty, shipped=shipped, selected=scan.selected
    )
    if inventory.accounted(done.stderr):
        return done
    yield from kept(
        log,
        text=b"ast-grep did not account for the requested sources and rules\n",
    )
    failure = yield from Err(FAILED)
    return failure
