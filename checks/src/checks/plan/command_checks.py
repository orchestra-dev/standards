import re
from functools import partial
from itertools import chain
from pathlib import PurePosixPath
from re import Match, search
from shlex import join
from typing import Final, NewType, final
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.record import amend, field, record, to
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from checks.base.pins import PinName, is_pin
from checks.base.values import Finding, Verdict
from checks.plan.units import PartScope, PerPart, Units
from checks.plan.verdicts import explained, verdict_of
lazy from checks.base.pins import Pins
lazy from checks.plan.declaration import Check

CHECKS_TOML: Final = PurePosixPath("checks.toml")
COMMAND_CHECK_KEYS: Final = FrozenOrderedSet[str](
    "name", "command", "tools", "reads", "paths", "packages", "cases"
)
NAME: Final = re.compile(r"[a-z][a-z0-9-]*")
GLOB: Final = re.compile(r"[*?{}\[\]]")
PIN: Final = re.compile(r"\$([A-Z][A-Z0-9_]*)")
CHECK_TABLE: Final = "[[check]]"
TABLES: Final = FrozenOrderedSet(
    "check", "part", "e2e", "specs", "fixtures", "baseline", "tools"
)
PART_E2E: Final = (
    f"{CHECKS_TOML}: a part's own {CHECKS_TOML} declares `[[e2e]]`, which"
    " the gate reads only from the root; fix: move the table to the root"
    f" {CHECKS_TOML}, beside the `[[part]]` tables, with `path` from the root"
)
COMMAND_CHECK_KEY_NAMES: Final = ", ".join(
    f"`{key}`" for key in COMMAND_CHECK_KEYS
)
STRINGS: Final = (
    "must be a list of strings; fix: write it as a list of non-empty strings"
)


@final
@record
class CommandCheck:
    name: str
    command: FrozenList[str]
    tools: FrozenList[PinName] = field(default_factory=FrozenList)
    reads: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    paths: FrozenList[PurePosixPath] = field(default_factory=FrozenList)
    packages: FrozenList[str] = field(default_factory=FrozenList)
    manifest: PurePosixPath | None = None


@final
@record
class CommandChecks:
    entries: FrozenList[CommandCheck]
    problems: FrozenList[str]


@final
@record
class InvalidPlace:
    text: str


type Place = PurePosixPath | InvalidPlace


@final
@record
class CommandCheckTable:
    name: str | None = None
    command: FrozenList[str] | None = None
    tools: FrozenList[str] | None = field(default_factory=FrozenList)
    reads: FrozenList[Place] | None = field(default_factory=FrozenList)
    paths: FrozenList[Place] | None = field(default_factory=FrozenList)
    packages: FrozenList[str] | None = field(default_factory=FrozenList)
    cases: Place | None = None
    unknown: FrozenList[str] = field(default_factory=FrozenList)


InputName = NewType("InputName", str)


@final
@record
class RunnerCase:
    name: str
    arguments: FrozenList[str] | None = None
    paths: FrozenList[InputName] = field(default_factory=FrozenList)
    reads: FrozenList[InputName] = field(default_factory=FrozenList)


@final
@record
class CaseManifest:
    case: FrozenList[RunnerCase]


type Manifests = OrderedMapping[PurePosixPath, Result[CaseManifest, Malformed]]
NO_MANIFESTS: Final = FrozenOrderedDict[
    PurePosixPath, Result[CaseManifest, Malformed]
]()


@final
@record
class EndToEndTable:
    path: PurePosixPath | None = None
    unknown: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class ChecksFile:
    checks: FrozenList[CommandCheckTable | None] = field(
        default_factory=FrozenList,
    )
    e2e: FrozenList[EndToEndTable | None] = field(default_factory=FrozenList)
    tables: FrozenList[str] = field(default_factory=FrozenList)


def unknown_keys(keys: Iterable[str], *, known: OrderedSet[str]) -> str:
    return ", ".join(sorted(key for key in keys if key not in known))


def relative_path(path: str | None) -> PurePosixPath | None:
    if path is None or "\x00" in path:
        return None
    pure = PurePosixPath(path)
    fits = (
        not pure.is_absolute()
        and ".." not in pure.parts
        and "\\" not in path
        and str(pure) == path
    )
    return pure if fits else None


def unknown_problem(where: str, *, unknown: str, known: str) -> str:
    return f"{where} has unknown keys: {unknown}; fix: remove them, keeping {known}"


def texts(value: OrderedSequence[str] | None) -> FrozenList[str] | None:
    return FrozenList.of(value) if value is not None and all(value) else None


def place(text: str) -> PurePosixPath | None:
    pure = relative_path(text)
    if pure is None or not pure.parts or GLOB.search(text):
        return None
    return pure


def places(value: OrderedSequence[str] | None) -> Iterator[Place] | None:
    named = texts(value)
    return (
        (place(text) or InvalidPlace(text=text) for text in named)
        if named is not None
        else None
    )


def located(value: Iterable[Place] | None) -> Iterator[PurePosixPath]:
    return (path for path in value or () if isinstance(path, PurePosixPath))


def place_problems(
    where: str,
    *,
    key: str,
    value: OrderedSequence[Place] | None,
    example: str,
) -> Iterator[str]:
    if value is None:
        yield f'{where} {key} {STRINGS}, such as `{key} = ["{example}"]`'
        return
    yield from (
        (
            f"{where} {key} names `{path.text}`, which is no folder or file; fix:"
            " name a folder or a file by its relative path, without globs,"
            f" such as `{example}`"
        )
        for path in value
        if isinstance(path, InvalidPlace)
    )


def package_problems(
    where: str,
    *,
    fields: CommandCheckTable,
    language: str,
    packages: OrderedSet[str] | None,
) -> Iterator[str]:
    named = texts(fields.packages) or FrozenList()
    if not named:
        return
    if packages is None:
        yield (
            f"{where} packages name workspace packages, which a {language}"
            " project has none of; fix: name the files in `paths` instead"
        )
        return
    yield from (
        (
            f"{where} names no workspace package `{name}`; fix: name a"
            f" package of the workspace, or remove `{name}`"
        )
        for name in named
        if name not in packages
    )


def tool_problems(
    where: str,
    *,
    value: OrderedSequence[str] | None,
) -> Iterator[str]:
    tools = texts(value)
    if tools is None:
        yield f'{where} tools {STRINGS}, such as `tools = ["NODE"]`'
        return
    yield from (
        (
            f"{where} names no pinned tool `{tool}`; fix: pin `{tool}` in"
            f" its tool source, or remove it from `tools`"
        )
        for tool in tools
        if not is_pin(tool)
    )


def command_problems(
    where: str,
    *,
    command: OrderedSequence[str] | None,
) -> Iterator[str]:
    words = texts(command)
    if not words:
        yield (
            f"{where} has no command; fix: set `command` to the list of"
            " arguments that runs the check, such as"
            ' `command = ["tools/scrub", "--check"]`'
        )
        return
    if any("\x00" in word for word in words):
        yield f"{where} contains a null byte; fix: use plain command arguments"
    if any(search(r"[\n\r\t]", word) for word in words):
        yield (
            f"{where} command holds a line break or a tab; fix: write each"
            " argument on one line without tabs, or move it into a script"
        )


def command_check_problems(
    where: str,
    *,
    fields: CommandCheckTable,
    language: str,
    packages: OrderedSet[str] | None,
) -> Iterator[str]:
    if unknown := unknown_keys(fields.unknown, known=COMMAND_CHECK_KEYS):
        yield unknown_problem(
            where,
            unknown=unknown,
            known=COMMAND_CHECK_KEY_NAMES,
        )
        return
    name, command = fields.name, fields.command
    if name is None or not NAME.fullmatch(name):
        yield (
            f"{where} has no name of lowercase letters, digits and -; fix: set"
            ' `name`, such as `name = "ip-scrub"`'
        )
    yield from command_problems(where, command=command)
    yield from tool_problems(where, value=fields.tools)
    for key, value, example in (
        ("reads", fields.reads, "shared"),
        ("paths", fields.paths, "src"),
    ):
        yield from place_problems(where, key=key, value=value, example=example)
    match fields.cases:
        case InvalidPlace():
            yield (
                f"{where} cases needs a relative file name; fix: point `cases` at"
                " a tracked TOML manifest in the part"
            )
        case PurePosixPath():
            yield from runner_problems(where, fields=fields)
        case None:
            pass
    if texts(fields.packages) is None:
        yield f'{where} packages {STRINGS}, such as `packages = ["core"]`'
    yield from package_problems(
        where,
        fields=fields,
        language=language,
        packages=packages,
    )


def runner_problems(where: str, *, fields: CommandCheckTable) -> Iterator[str]:
    match fields.command:
        case [program, *_] if "/" in program:
            if place(program.removeprefix("./")) is None or PIN.search(program):
                yield (
                    f"{where} case runner has no stable path; fix: use"
                    " a tracked script relative to the part"
                )
        case [_, *_] if not (fields.paths or fields.reads):
            yield (
                f"{where} case runner has no shared inputs; fix: name the"
                " runner sources in `paths` or use a tracked script"
            )
        case _:
            pass


def parse_command_check(fields: CommandCheckTable) -> CommandCheck:
    return CommandCheck(
        name=str(fields.name),
        command=texts(fields.command) or FrozenList(),
        tools=FrozenList.of(
            tool for tool in texts(fields.tools) or () if is_pin(tool)
        ),
        reads=FrozenList.of(located(fields.reads)),
        paths=FrozenList.of(located(fields.paths)),
        packages=texts(fields.packages) or FrozenList(),
        manifest=fields.cases
        if isinstance(fields.cases, PurePosixPath)
        else None,
    )


def repeats(
    where: str,
    *,
    fields: CommandCheckTable,
    earlier: Iterable[str | None],
) -> FrozenList[str]:
    repeat = (
        f"{where} repeats the name `{fields.name}`; fix:"
        " give each check its own name"
    )
    return FrozenList.of((repeat,) if fields.name in earlier else ())


def case_fields(row: RunnerCase) -> CommandCheckTable:
    return CommandCheckTable(
        name=row.name,
        command=row.arguments
        if row.arguments is not None
        else FrozenList(row.name),
        paths=case_places(row.paths),
        reads=case_places(row.reads),
    )


def case_places(items: OrderedSequence[str]) -> FrozenList[Place] | None:
    parsed = places(items)
    return FrozenList.of(parsed) if parsed is not None else None


def case_paths(
    shared: CommandCheck,
    *,
    case: CommandCheck,
) -> FrozenList[PurePosixPath]:
    paths = shared.paths + case.paths
    if not (paths or shared.reads or case.reads):
        return paths
    program, *_ = shared.command
    if (
        "/" in program
        and (runner := place(program.removeprefix("./")))
        and runner not in paths
    ):
        return FrozenList(*paths, runner)
    return paths


def invocation(
    shared: CommandCheck,
    *,
    case: CommandCheck,
) -> CommandCheck:
    return amend(
        shared,
        to(
            CommandCheck,
            name=f"{shared.name}.{case.name}",
            command=shared.command + case.command,
            paths=case_paths(shared, case=case),
            reads=shared.reads + case.reads,
        ),
    )


def rejected(problem: str) -> CommandChecks:
    return CommandChecks(entries=FrozenList(), problems=FrozenList(problem))


def expanded(
    shared: CommandCheck,
    *,
    manifests: Manifests,
) -> CommandChecks:
    path = shared.manifest
    if path is None:
        return CommandChecks(entries=FrozenList(shared), problems=FrozenList())
    match manifests.get(path):
        case Ok(CaseManifest(case=[_, *_] as rows)):
            pass
        case Ok():
            return rejected(
                f"{path}: empty case list; fix: declare at least one `[[case]]`"
            )
        case Err(error):
            return rejected(
                f"{path}: {error.message}; fix: correct the case manifest"
            )
        case None:
            return rejected(
                f"{path}: case manifest unavailable; fix: name a tracked file in the part"
            )
    cases = checked_entries(
        FrozenList.of(case_fields(row) for row in rows),
        source=path,
        language="case",
        packages=None,
    )
    return CommandChecks(
        entries=FrozenList.of(
            invocation(shared, case=case) for case in cases.entries
        ),
        problems=cases.problems,
    )


def checked_entries(
    entries: OrderedSequence[CommandCheckTable],
    *,
    source: PurePosixPath,
    language: str,
    packages: OrderedSet[str] | None,
) -> CommandChecks:
    names = FrozenList.of(str(fields.name) for fields in entries)
    kind = "check" if source == CHECKS_TOML else "case"
    checked = FrozenList.of(
        (
            fields,
            FrozenList(
                *command_check_problems(
                    where := f"{source}: {kind} {index + 1}",
                    fields=fields,
                    language=language,
                    packages=packages,
                ),
                *repeats(where, fields=fields, earlier=names[:index]),
            ),
        )
        for index, fields in enumerate(entries)
    )
    return CommandChecks(
        entries=FrozenList.of(
            parse_command_check(fields)
            for fields, found in checked
            if not found
        ),
        problems=FrozenList.of(
            chain.from_iterable(found for _, found in checked)
        ),
    )


def load(
    document: Result[ChecksFile, Malformed] | None,
    *,
    language: str,
    packages: Iterable[str] | None,
    manifests: Manifests = NO_MANIFESTS,
) -> CommandChecks:
    match document:
        case Err():
            problem = f"{CHECKS_TOML}: {document.error.message}; fix: correct the TOML there"
            return CommandChecks(
                entries=FrozenList(),
                problems=FrozenList(problem),
            )
        case Ok(data):
            pass
        case None:
            data = ChecksFile()
    available = FrozenOrderedSet.of(packages) if packages is not None else None
    tables = data.tables
    problems = FrozenList.of(
        f"{CHECKS_TOML}: unknown table `{key}`; fix: remove it, or make it a {CHECK_TABLE}"
        for key in tables
        if key not in TABLES
    ) + FrozenList.of(
        (PART_E2E,) if "e2e" in tables and "part" not in tables else (),
    )
    entries = FrozenList.of(
        entry or CommandCheckTable() for entry in data.checks
    )
    checked = checked_entries(
        entries,
        source=CHECKS_TOML,
        language=language,
        packages=available,
    )
    groups = FrozenList.of(
        expanded(check, manifests=manifests) for check in checked.entries
    )
    return CommandChecks(
        entries=FrozenList.of(
            chain.from_iterable(group.entries for group in groups)
        ),
        problems=FrozenList(
            *problems,
            *checked.problems,
            *chain.from_iterable(group.problems for group in groups),
        ),
    )


def line(check: CommandCheck) -> str:
    return join(check.command)


DIFFERENCE: Final = "checks-finding:"


def command_verdict(
    check: Check | CommandCheck,
    *,
    status: int,
    log: str,
) -> Verdict:
    match check:
        case CommandCheck(manifest=PurePosixPath()):
            pass
        case _:
            return explained(verdict_of(status), log=log)
    findings = FrozenList.of(
        Finding(
            rule=check.name,
            message=row.removeprefix(DIFFERENCE).strip()
            or "Missing case difference",
        )
        for row in log.splitlines()
        if row.startswith(DIFFERENCE)
    )
    return explained(
        verdict_of(1 if findings else status, findings=findings), log=log
    )


def pin(found: Match[str], *, check: CommandCheck, pins: Pins) -> str:
    name = found.group(1)
    if is_pin(name) and name in check.tools:
        return pins.version(name)
    return found.group()


def argv(check: CommandCheck, *, pins: Pins) -> Iterator[str]:
    return (
        PIN.sub(partial(pin, check=check, pins=pins), word)
        for word in check.command
    )


def unit_tool(check: CommandCheck) -> str:
    if check.manifest is None:
        return line(check)
    return join((
        str(check.manifest),
        line(check),
        join(map(str, check.paths)),
        join(map(str, check.reads)),
    ))


def units_of(check: CommandCheck) -> Units:
    return Units(
        grain=PerPart(
            scope=PartScope.WHOLE if check.reads else PartScope.PART,
            paths=check.paths,
            reads=check.reads,
        ),
        tool=unit_tool(check),
    )


@final
@record
class WholeProject: ...


@final
@record
class NamedPackages: ...


type CommandCheckScope = WholeProject | NamedPackages


def nameable(
    packages: Iterable[str],
    *,
    scope: CommandCheckScope,
) -> FrozenList[str] | None:
    return FrozenList.of(packages) if isinstance(scope, NamedPackages) else None
