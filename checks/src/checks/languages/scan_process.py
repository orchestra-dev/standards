from functools import partial
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
from stat import S_ISDIR, S_ISREG
from typing import Final, Never, NotRequired, TypedDict, final
lazy from collections.abc import Iterable
lazy from pathlib import PurePath

import std.files
from librarian.core.digests import blob_id
from librarian.core.hermetic import Isolation, ProcessProfile
from librarian.shell.process_inputs import InputTree, ProcessInputs
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, collected, do, effect
from std.record import record
from std.result import Err, Ok, catching
lazy from std.collections import OrderedMapping, OrderedSet
lazy from std.result import Result

from checks.base import ast_grep
from checks.base.exceptions import RULES
from checks.languages.judging import utf8
from checks.languages.tools import ast_grep_cli
from checks.plan.declaration import Invocation
from checks.plan.verdicts import FAILED
from checks.runtime.decoder import decode_yaml
from checks.runtime.isolation import (
    ENVIRONMENT,
    ProcessResult,
    ProjectCommands,
    ProjectProcess,
    sources,
)
from checks.runtime.native import available, linked
from checks.runtime.process import kept, reported
from checks.runtime.runner import log_of
lazy from checks.base.ast_grep import RuleGrammar
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context
lazy from checks.runtime.isolation import ToolProcess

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


def supported(document: RuleConfig, *, grammar: RuleGrammar | None) -> bool:
    if grammar is None:
        return True
    match document.get("testConfigs"):
        case None | [{"testDir": "tests"}]:
            pass
        case _:
            return False
    globs = document.get("languageGlobs")
    if grammar != "python":
        return not globs
    match globs:
        case {"Python": ["*.pyw"]}:
            return len(globs) == 1
        case _:
            return False


def configuration(
    data: bytes,
    *,
    grammar: RuleGrammar | None = None,
) -> FrozenList[str] | None:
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
    if not supported(document, grammar=grammar):
        return None
    match document.get("utilDirs", FrozenList[str]()):
        case []:
            return FrozenList(("rules",))
        case ["utils"]:
            return FrozenList(("rules", "utils"))
        case _:
            return None


@effect
async def rule_directory(
    source: Path,
    *,
    expected: OrderedSet[str] | None,
) -> Result[bool, OSError]:
    entries = source.iterdir

    @catching(OSError)
    def batch() -> bool:
        files = FrozenList(entries())
        if (
            expected is not None
            and FrozenOrderedSet(path.stem for path in files) != expected
        ):
            return False
        return all(
            path.suffix == ".yml" and path.info.is_file(follow_symlinks=False)
            for path in files
        )

    return await blocking.call(batch)


@do
def rule_inputs(
    config: Path,
    *,
    expected: OrderedSet[str],
    grammar: RuleGrammar | None = None,
) -> Steps[InputTree | None, OSError]:
    info = yield from (config >> std.files.file_stat(follow_symlinks=False))
    if config.name not in ast_grep.CONFIGS or not S_ISREG(info.st_mode):
        return None
    data = yield from (config >> std.files.read(bytes))
    directories = configuration(data, grammar=grammar)
    if directories is None:
        return None
    for directory in directories:
        source = config.parent / directory
        stat = yield from (source >> std.files.file_stat(follow_symlinks=False))
        if not S_ISDIR(stat.st_mode):
            return None
        valid = yield from rule_directory(
            source, expected=expected if directory == "rules" else None
        )
        if not valid:
            return None
    trees = FrozenOrderedSet(map(PurePosixPath, directories))
    return InputTree(
        root=config.parent,
        files=FrozenOrderedDict(((PurePosixPath(config.name), blob_id(data)),)),
        trees=trees,
    )


@final
@record
class RuleScan:
    config: Path
    files: FrozenOrderedSet[PurePosixPath]
    selected: FrozenList[str]
    shipped: FrozenOrderedSet[str] | None
    grammar: RuleGrammar | None = None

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
    def declared(
        self,
        context: Context,
        *,
        runtime: OrderedMapping[PurePosixPath, Path],
    ) -> Steps[ProcessInputs | None, Never]:
        inputs = sources(context, files=self.files)
        if self.shipped is None or not inputs:
            return None
        resources = rule_inputs(self.config, expected=self.shipped)
        match (yield from resources.merged()):
            case InputTree() as rules:
                pass
            case _:
                return None
        project = InputTree(root=context.project, files=inputs)
        mounts = FrozenOrderedDict[PurePosixPath, Path | InputTree]((
            *runtime.items(),
            (WORK, project),
            (RULES_ROOT, rules),
        ))
        config = RULES_ROOT / self.config.name
        return ProcessInputs(
            directory=WORK,
            program=TOOL,
            readonly=mounts,
            arguments=self.arguments(config, inspect=INSPECT),
            environment=ENVIRONMENT,
        )


@do
def runtime_files(
    context: Context,
) -> Steps[FrozenOrderedDict[PurePosixPath, Path] | None, Never]:
    tools = context.tools
    if not available(tools, environment=ENVIRONMENT):
        return None
    version = context.pins.AST_GREP
    match (yield from blocking.call(partial(installed, version)).merged()):
        case Path() as binary:
            path = yield from (binary >> std.files.resolved_path).merged()
        case _:
            return None
    match path:
        case Path() as source:
            libraries = yield from linked(
                source, tools=tools, environment=ENVIRONMENT
            )
        case _:
            return None
    return (
        FrozenOrderedDict(((TOOL, source), *libraries.items()))
        if libraries is not None
        else None
    )


@do
def declared_commands(
    context: Context,
    *,
    planned: OrderedMapping[str, RuleScan],
) -> Steps[ProjectCommands | None, Never]:
    if not any(scan.shipped is not None for scan in planned.values()):
        return None
    runtime = yield from runtime_files(context)
    if runtime is None:
        return None

    @do
    def declare(
        name: str,
        scan: RuleScan,
    ) -> Steps[tuple[str, ProcessInputs | None], Never]:
        inputs = yield from scan.declared(context, runtime=runtime)
        return name, inputs

    available_commands = yield from collected(
        (
            declare(name, scan)
            for name, scan in planned.items()
            if scan.shipped is not None
        ),
        at_once=1,
    )
    commands = FrozenOrderedDict(
        (name, inputs)
        for name, inputs in available_commands
        if inputs is not None
    )
    return (
        ProjectCommands(
            inputs=commands,
            probe=FrozenList(("--version",)),
            expected=f"ast-grep {context.pins.AST_GREP}".encode(),
        )
        if commands
        else None
    )


@do
def run_scan(
    context: Context,
    *,
    scan: RuleScan,
    tool: ToolProcess | None,
    output: Path,
) -> Steps[ProcessResult, Verdict]:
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
            return ProcessResult(finished=unscoped)
    job = ProjectProcess(
        context=context,
        host=scan.host(context, output=output, inspect=INSPECT),
        log=log,
        output=output,
        requested=requested,
    )
    inputs = sources(context, files=scan.files)
    result = yield from job.run(tool)
    done = result.finished
    if done.status == 1 and not done.stdout.strip():
        yield from Err(FAILED)
    if done.status not in {0, 1}:
        return result
    empty = FrozenOrderedSet(
        path for path, digest in inputs.items() if digest == EMPTY
    )
    inventory = ast_grep.Inventory(
        files=scan.files, empty=empty, shipped=shipped, selected=scan.selected
    )
    if inventory.accounted(done.stderr):
        return result
    yield from kept(
        log,
        text=b"ast-grep did not account for the requested sources and rules\n",
    )
    failure = yield from Err(FAILED)
    return failure
