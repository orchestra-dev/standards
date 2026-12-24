from functools import partial
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
from typing import Final, Never, NotRequired, TypedDict, final
lazy from collections.abc import Callable, Iterable
lazy from pathlib import PurePath

import std.files
from librarian.core.digests import blob_id
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.shell.isolation import Namespace
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, do
from std.record import record
from std.result import Err, Ok, catching
lazy from std.collections import OrderedSequence

from checks.base import ast_grep
from checks.base.exceptions import RULES
from checks.languages.tools import ast_grep_cli
from checks.plan.declaration import Finished, Invocation
from checks.plan.verdicts import FAILED
from checks.runtime.decoder import decode_yaml
from checks.runtime.isolation import ProjectProcess, ToolProcess, sources
from checks.runtime.process import kept, reported
from checks.runtime.runner import log_of
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context

EMPTY: Final = blob_id(b"")
INSPECT: Final = FrozenList(("--inspect=entity",))
WORK: Final = PurePosixPath("/work")
TOOL: Final = PurePosixPath("/tools/ast-grep")
RULES_ROOT: Final = PurePosixPath("/rules")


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


@do
def configuration(config: Path) -> Steps[FrozenList[str] | None, Never]:
    match (yield from (config >> std.files.read(str)).merged()):
        case str() as text:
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

    def tool(
        self,
        folder: Path,
        *,
        binary: Path,
        directories: OrderedSequence[str],
        version: str,
    ) -> ToolProcess:
        config = RULES_ROOT / self.config.name
        mounts = FrozenOrderedDict((
            (PurePosixPath("/lib"), PurePosixPath("/lib")),
            (PurePosixPath("/lib64"), PurePosixPath("/lib64")),
            (TOOL, PurePosixPath(binary)),
            (WORK, PurePosixPath(folder)),
            (config, PurePosixPath(self.config)),
            *(
                (RULES_ROOT / name, PurePosixPath(self.config.parent / name))
                for name in directories
            ),
        ))
        arguments = self.arguments(config, inspect=INSPECT)
        return ToolProcess(
            namespace=Namespace(directory=WORK, readonly=mounts),
            program=TOOL,
            arguments=arguments,
            probe=FrozenList(("--version",)),
            expected=f"ast-grep {version}".encode(),
        )

    @do
    def declared(
        self,
        version: str,
    ) -> Steps[Callable[[Path], ToolProcess] | None, Never]:
        match (yield from blocking.call(partial(installed, version)).merged()):
            case Path() as binary:
                path = yield from (binary >> std.files.resolved_path).merged()
            case _:
                return None
        match path, (yield from configuration(self.config)):
            case Path() as source, FrozenList() as directories:
                return partial(
                    self.tool,
                    binary=source,
                    directories=directories,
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
    command = yield from scan.declared(context.pins.AST_GREP)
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
