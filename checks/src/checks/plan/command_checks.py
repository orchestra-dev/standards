import re
from dataclasses import field
from functools import partial
from itertools import chain
from pathlib import PurePosixPath
from re import Match
from shlex import join
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedSequence,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.base.pins import PinName, is_pin
from checks.plan.units import PartScope, PerPart, Units
lazy from checks.base.pins import Pins

CHECKS_TOML: Final = PurePosixPath("checks.toml")
COMMAND_CHECK_KEYS: Final = FrozenOrderedSet[str]((
    "name",
    "command",
    "tools",
    "reads",
    "paths",
    "packages",
))
NAME: Final = re.compile(r"[a-z][a-z0-9-]*")
GLOB: Final = re.compile(r"[*?{}\[\]]")
PIN: Final = re.compile(r"\$([A-Z][A-Z0-9_]*)")
CHECK_TABLE: Final = "[[check]]"
TABLES: Final = FrozenOrderedSet((
    "check",
    "part",
    "e2e",
    "specs",
    "fixtures",
    "baseline",
    "tools",
))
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
    unknown: FrozenList[str] = field(default_factory=FrozenList)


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
    if path is None:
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
    return FrozenList(value) if value is not None and all(value) else None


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
    if any("\n" in word or "\t" in word for word in words):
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
    if texts(fields.packages) is None:
        yield f'{where} packages {STRINGS}, such as `packages = ["core"]`'
    yield from package_problems(
        where,
        fields=fields,
        language=language,
        packages=packages,
    )


def parse_command_check(fields: CommandCheckTable) -> CommandCheck:
    return CommandCheck(
        name=str(fields.name),
        command=texts(fields.command) or FrozenList(),
        tools=FrozenList(
            tool for tool in texts(fields.tools) or () if is_pin(tool)
        ),
        reads=FrozenList(located(fields.reads)),
        paths=FrozenList(located(fields.paths)),
        packages=texts(fields.packages) or FrozenList(),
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
    return FrozenList((repeat,) if fields.name in earlier else ())


def load(
    document: Result[ChecksFile, Malformed] | None,
    *,
    language: str,
    packages: Iterable[str] | None,
) -> CommandChecks:
    match document:
        case Err():
            problem = f"{CHECKS_TOML}: {document.error.message}; fix: correct the TOML there"
            return CommandChecks(
                entries=FrozenList(),
                problems=FrozenList((problem,)),
            )
        case Ok(data):
            pass
        case None:
            data = ChecksFile()
    available = FrozenOrderedSet(packages) if packages is not None else None
    tables = data.tables
    problems = FrozenList(
        f"{CHECKS_TOML}: unknown table `{key}`; fix: remove it, or make it a {CHECK_TABLE}"
        for key in tables
        if key not in TABLES
    ) + FrozenList(
        (PART_E2E,) if "e2e" in tables and "part" not in tables else (),
    )
    entries = FrozenList(entry or CommandCheckTable() for entry in data.checks)
    names = FrozenList(str(fields.name) for fields in entries)
    checked = FrozenList(
        (
            fields,
            FrozenList((
                *command_check_problems(
                    where := f"{CHECKS_TOML}: check {index + 1}",
                    fields=fields,
                    language=language,
                    packages=available,
                ),
                *repeats(where, fields=fields, earlier=names[:index]),
            )),
        )
        for index, fields in enumerate(entries)
    )
    return CommandChecks(
        entries=FrozenList(
            parse_command_check(fields)
            for fields, found in checked
            if not found
        ),
        problems=FrozenList((
            *problems,
            *chain.from_iterable(found for _, found in checked),
        )),
    )


def line(check: CommandCheck) -> str:
    return join(check.command)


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


def units_of(check: CommandCheck) -> Units:
    return Units(
        grain=PerPart(
            scope=PartScope.WHOLE if check.reads else PartScope.PART,
            paths=check.paths,
            reads=check.reads,
        ),
        tool=line(check),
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
    return FrozenList(packages) if isinstance(scope, NamedPackages) else None
