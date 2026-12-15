import re
from dataclasses import field, replace
from pathlib import PurePosixPath
from typing import Final, NewType, final
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from std.collections import OrderedMapping

from checks.base.globs import Glob, InvalidGlob, parse_glob
from checks.base.items import listed
from checks.base.modules import module_name, within
from checks.base.schema import Records, Schema, Wanted, decoded
from checks.base.sides import SIDES
lazy from checks.base.collections import ReadableMapping, ReadableSequence
lazy from checks.base.comments import Source
lazy from checks.base.items import FindingItem
lazy from checks.base.sides import Side

EXCEPTIONS: Final = "exceptions.toml"
COUNT: Final = "count"
FIELDS: Final = FrozenOrderedSet(("path", "rule", "reason", COUNT))
NAMES: Final = "names"
BINARIES: Final = "binaries"
DEPENDENCIES: Final = "dependencies"
LISTS: Final = FrozenOrderedSet((NAMES, BINARIES, DEPENDENCIES))
FLAKY: Final = "flaky"
COMMENT: Final = "comment"
RECORD_FORMAT: Final = "record-format"
MODE: Final = "mode"
SHELL_SCRIPT: Final = "shell-script"
YAML_CONFIG: Final = "yaml-config"
PARTS: Final = "parts"
MARKDOWN: Final = "markdown"
UNUSED: Final = "unused"
STR001: Final = "STR001"
STR002: Final = "STR002"
STRUCTURE_CODES: Final = FrozenOrderedSet((STR001, STR002))
RULES: Final = "rules"
PURITY: Final = re.compile(r"PUR\d{3}(?::[\w.]+)?")
STRUCTURE_KEY: Final = re.compile(r"(STR\d{3})(?::([^:]+))?")
NAMED: Final = FrozenOrderedSet((
    FLAKY,
    COMMENT,
    RECORD_FORMAT,
    MODE,
    SHELL_SCRIPT,
    YAML_CONFIG,
    PARTS,
    MARKDOWN,
    UNUSED,
))
RULE_KEY: Final = re.compile(
    rf"(?!(?:{'|'.join(NAMED)})$)[a-z][a-z0-9]*(?:-[a-z0-9]+)*",
)


def qualified_key(code: str, *, qualifier: str) -> str:
    return f"{code}:{qualifier}" if qualifier else code


@final
@record
class StructureKey:
    code: str
    qualifier: str = ""

    def written(self) -> str:
        return qualified_key(self.code, qualifier=self.qualifier)

    def display(self) -> str:
        return self.code

    def covers(self, found: StructureKey) -> bool:
        return self.code == found.code and (
            not self.qualifier or self.qualifier == found.qualifier
        )


RuleId = NewType("RuleId", str)
Count = NewType("Count", int)


@final
@record
class RuleKey:
    rule_id: RuleId

    def written(self) -> str:
        return self.rule_id

    def display(self) -> str:
        return self.rule_id


type PythonExceptionKey = StructureKey | RuleKey
type ExceptionKey = str | PythonExceptionKey


def read_python_key(rule: str) -> PythonExceptionKey | None:
    if match := STRUCTURE_KEY.fullmatch(rule):
        code, qualifier = match.groups(default="")
        if qualifier and not all(
            part.isidentifier() for part in qualifier.split(".")
        ):
            return None
        return StructureKey(code=code, qualifier=qualifier)
    if RULE_KEY.fullmatch(rule):
        return RuleKey(rule_id=RuleId(rule))
    return None


def python_finding_key(code: str, *, scope: str) -> ExceptionKey:
    match code:
        case _ if code == RULES:
            return RuleKey(rule_id=RuleId(scope))
        case _ if code in STRUCTURE_CODES:
            return StructureKey(code=code, qualifier=scope)
        case _:
            return qualified_key(code, qualifier=scope)


def python_key_covers(key: PythonExceptionKey, *, found: ExceptionKey) -> bool:
    other = read_python_key(found) if isinstance(found, str) else found
    if isinstance(key, StructureKey) and isinstance(other, StructureKey):
        return key.covers(other)
    return key == other


def purity_covers(excepted: str, *, found: str) -> bool:
    code, _, qualifier = excepted.partition(":")
    found_code, _, found_qualifier = found.partition(":")
    return code == found_code and (
        not qualifier
        or within(module_name(found_qualifier), roots=(module_name(qualifier),))
    )


def rule_covers(excepted: str, *, found: ExceptionKey) -> bool:
    key = read_python_key(excepted)
    if key is not None:
        return python_key_covers(key, found=found)
    if isinstance(found, str) and PURITY.fullmatch(excepted):
        return purity_covers(excepted, found=found)
    return excepted == found


@final
@record
class ExceptionEntry:
    path: Glob
    rule: str
    reason: str
    names: FrozenList[str] = field(default_factory=FrozenList)
    binaries: FrozenList[str] = field(default_factory=FrozenList)
    dependencies: FrozenList[str] = field(default_factory=FrozenList)
    count: Count | None = None

    def whole_path(self) -> bool:
        return not (self.names or self.binaries or self.dependencies)

    def covers(
        self,
        rule: ExceptionKey,
        *,
        path: str,
        item: FindingItem,
    ) -> bool:
        return (
            rule_covers(self.rule, found=rule)
            and self.path.matches(PurePosixPath(path))
            and (self.whole_path() or listed(item, names=self.names))
        )


@final
@record
class Issue:
    location: str
    message: str
    rule: str = ""
    entry: str = ""


@final
@record
class Exceptions:
    entries: FrozenList[ExceptionEntry]
    problems: FrozenList[Issue]
    skipped: FrozenOrderedSet[str] = field(
        default_factory=FrozenOrderedSet[str]
    )

    def covers(
        self,
        rule: ExceptionKey,
        *,
        path: str,
        item: FindingItem,
    ) -> bool:
        return any(
            rule_covers(skipped, found=rule) for skipped in self.skipped
        ) or any(
            entry.covers(rule, path=path, item=item) for entry in self.entries
        )

    def paths(self, rule: str) -> FrozenList[Glob]:
        return FrozenList(
            entry.path
            for entry in self.entries
            if rule_covers(entry.rule, found=rule)
        )


@final
@record
class ExceptedSources:
    parsed: OrderedMapping[str, Source]
    exceptions: Exceptions


def item_path(name: str) -> bool:
    return all(part.isidentifier() for part in name.split("."))


def parse_names(
    where: str,
    *,
    names: Iterable[str] | None,
) -> Result[FrozenList[str], Issue]:
    texts = FrozenList(item.strip() for item in names or ())
    if texts and all(map(item_path, texts)):
        return Ok(texts)
    return Err(
        Issue(
            location=EXCEPTIONS,
            message=(
                f"{where} needs `names` as a list of dotted item paths such as"
                " `Class.method` or `Type.Trait`; fix: give each name as an"
                " item path, or remove `names`"
            ),
        ),
    )


def parse_manifest_names(
    where: str,
    *,
    key: str,
    values: Iterable[str] | None,
) -> Result[FrozenList[str], Issue]:
    texts = FrozenList(item.strip() for item in values or ())
    if texts and all(texts):
        return Ok(texts)
    return Err(
        Issue(
            location=EXCEPTIONS,
            message=(
                f"{where} needs `{key}` as a list of the package.json's {key}"
                f" such as `wasm-pack`; fix: give each as a non-empty string,"
                f" or remove `{key}`"
            ),
        ),
    )


def invalid_path(where: str, *, glob: InvalidGlob) -> Issue:
    return Issue(
        location=EXCEPTIONS,
        message=(
            f"{where} has the path `{glob.text}`, which {glob.reason}; fix:"
            " give a relative glob of `/`-separated names, such as `src/**`"
        ),
    )


def unlisted() -> Result[FrozenList[str], Issue]:
    return Ok(FrozenList())


@final
@record
class UnreadCount: ...


def table_count(value: int | None, *, given: bool) -> int | UnreadCount | None:
    if not given:
        return None
    return value if value is not None else UnreadCount()


def parse_count(
    where: str,
    *,
    count: int | UnreadCount | None,
) -> Result[Count | None, Issue]:
    match count:
        case None:
            return Ok(None)
        case int() if count >= 1:
            return Ok(Count(count))
        case _:
            return Err(
                Issue(
                    location=EXCEPTIONS,
                    message=(
                        f"{where} needs `count` as a whole number of at least"
                        " 1, the findings the row waives; fix: write the"
                        " number of findings, or remove `count`"
                    ),
                ),
            )


@final
@record
class ExceptionTable:
    path: Glob | InvalidGlob | None = None
    rule: str | None = None
    reason: str | None = None
    names: FrozenList[str] | None = None
    binaries: FrozenList[str] | None = None
    dependencies: FrozenList[str] | None = None
    count: int | UnreadCount | None = None
    unknown: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class ExceptionsFile:
    tables: FrozenList[ExceptionTable | None] = field(
        default_factory=FrozenList,
    )
    unknown: FrozenList[str] = field(default_factory=FrozenList)


def trimmed(value: str | None) -> str | None:
    return (value or "").strip() or None


def table_path(value: str | None) -> Glob | InvalidGlob | None:
    text = trimmed(value)
    return parse_glob(text) if text is not None else None


def known_field(key: str) -> bool:
    return key in FIELDS or key in LISTS


def required(
    where: str,
    *,
    table: ExceptionTable,
) -> Result[ExceptionEntry, Issue]:
    match table:
        case ExceptionTable(unknown=unknown) if unknown:
            keys = ", ".join(sorted(unknown))
            return Err(
                Issue(
                    location=EXCEPTIONS,
                    message=(
                        f"{where} has unknown keys: {keys}; fix: remove them,"
                        " leaving only path, rule, reason, count, names,"
                        " binaries and dependencies"
                    ),
                ),
            )
        case ExceptionTable(
            path=Glob() as path,
            rule=str() as rule,
            reason=str() as reason,
        ):
            return Ok(ExceptionEntry(path=path, rule=rule, reason=reason))
        case ExceptionTable(
            path=InvalidGlob() as glob,
            rule=str(),
            reason=str(),
        ):
            return Err(invalid_path(where, glob=glob))
        case _:
            return Err(
                Issue(
                    location=EXCEPTIONS,
                    message=(
                        f"{where} needs a path, a rule and a reason; fix: give"
                        " it a non-empty `path`, `rule` and `reason`"
                    ),
                ),
            )


def parse_entry(
    index: int,
    *,
    entry: ExceptionTable | None,
) -> Result[ExceptionEntry, Issue]:
    table = entry or ExceptionTable()
    where = f"exception {index + 1}"
    bare = required(where, table=table)
    if isinstance(bare, Err):
        return bare
    names = (
        parse_names(where, names=table.names)
        if table.names is not None
        else unlisted()
    )
    binaries = (
        parse_manifest_names(where, key=BINARIES, values=table.binaries)
        if table.binaries is not None
        else unlisted()
    )
    dependencies = (
        parse_manifest_names(where, key=DEPENDENCIES, values=table.dependencies)
        if table.dependencies is not None
        else unlisted()
    )
    found = collected((names, binaries, dependencies))
    if isinstance(found, Err):
        return Err(found.error)
    count = parse_count(where, count=table.count)
    if isinstance(count, Err):
        return Err(count.error)
    named, binary, dependency = found.value
    return Ok(
        replace(
            bare.value,
            names=named,
            binaries=binary,
            dependencies=dependency,
            count=count.value,
        ),
    )


EXCEPTION_DOCUMENT: Final[Schema[ExceptionsFile]] = Schema(
    name="ExceptionDocument",
)


def load(document: Result[ExceptionsFile, Malformed] | None) -> Exceptions:
    if isinstance(document, Err):
        problem = Issue(
            location=EXCEPTIONS,
            message=f"invalid TOML: {document.error.message}; fix: correct the TOML where the error points",
        )
        return Exceptions(entries=FrozenList(), problems=FrozenList((problem,)))
    data = document.value if document is not None else ExceptionsFile()
    results = FrozenList(
        parse_entry(index, entry=entry)
        for index, entry in enumerate(data.tables)
    )
    entries = FrozenList(
        result.value for result in results if isinstance(result, Ok)
    )
    problems = FrozenList(
        result.error for result in results if isinstance(result, Err)
    )
    unknown = FrozenList(
        Issue(
            location=EXCEPTIONS,
            message=f"unknown table `{key}`; fix: remove it",
        )
        for key in data.unknown
    )
    return Exceptions(
        entries=entries,
        problems=problems + unknown + repeated(entries),
    )


def repeated(entries: Iterable[ExceptionEntry]) -> FrozenList[Issue]:
    rules = FrozenList(entry.rule for entry in entries if entry.count is None)
    return FrozenList(
        Issue(
            location=EXCEPTIONS,
            message=(
                f"rule `{rule}` has {rules.count(rule)} exceptions, so the rule"
                " is shaped wrong; fix: reshape the rule or the code until it"
                " needs at most one"
            ),
        )
        for rule in FrozenOrderedSet(rules)
        if rules.count(rule) > 1
    )


def unused_by_name(
    entries: Iterable[ExceptionEntry],
) -> FrozenList[ExceptionEntry]:
    return FrozenList(
        entry
        for entry in entries
        if not entry.whole_path() and entry.rule == UNUSED
    )


def mixed_unused(
    entries: Iterable[ExceptionEntry],
    *,
    sided: ReadableSequence[tuple[str, Side]],
) -> bool:
    return any(
        len(
            FrozenOrderedSet(
                side
                for path, side in sided
                if entry.path.matches(PurePosixPath(path))
            ),
        )
        == len(SIDES)
        for entry in entries
        if entry.rule == UNUSED and entry.whole_path()
    )


def rule_files(
    folders: ReadableSequence[str],
    *,
    banned: ReadableSequence[str],
) -> FrozenOrderedDict[str, RuleKey]:
    return FrozenOrderedDict(
        (f"{folder}/{rule}.yml", RuleKey(rule_id=RuleId(rule)))
        for rule in banned
        for folder in folders
    )


@final
@record
class AstGrepRule:
    id: RuleId


RULE_DEFINITION: Final[Schema[AstGrepRule]] = Schema(name="RuleDefinition")


def rule_wanted(
    files: ReadableMapping[str, RuleKey],
    *,
    texts: ReadableMapping[str, str],
) -> FrozenList[Wanted]:
    return FrozenList(
        Wanted(schema=RULE_DEFINITION, text=source)
        for path in files
        if (source := texts.get(path)) is not None
    )


def defines_rule(
    definition: Result[AstGrepRule, Malformed],
    *,
    key: RuleKey,
) -> bool:
    return isinstance(definition, Ok) and definition.value.id == key.rule_id


def rule_definitions(
    files: ReadableMapping[str, RuleKey],
    *,
    texts: ReadableMapping[str, str],
    records: Records,
) -> FrozenOrderedSet[RuleKey]:
    return FrozenOrderedSet(
        key
        for path, key in files.items()
        if (source := texts.get(path)) is not None
        and defines_rule(
            decoded(records, schema=RULE_DEFINITION, source=source),
            key=key,
        )
    )


def same_row(entry: ExceptionEntry, *, other: ExceptionEntry) -> bool:
    return (
        entry.path == other.path
        and entry.rule == other.rule
        and entry.names == other.names
    )


def risen(
    entry: ExceptionEntry,
    *,
    count: Count,
    before: Iterable[ExceptionEntry],
) -> str:
    earlier = next(
        (other for other in before if same_row(entry, other=other)),
        None,
    )
    if earlier is None:
        return (
            f"adds a counted row with `count = {count}`, which HEAD's first"
            " parent lacks; fix: change the code to pass the rule, or remove"
            " the row"
        )
    if earlier.count is not None and count > earlier.count:
        return (
            f"raises `count` from {earlier.count} to {count} since HEAD's"
            f" first parent; fix: change the code until the rule finds"
            f" {earlier.count} or fewer, and write that count"
        )
    return ""


def ratcheted(
    before: ReadableSequence[ExceptionEntry],
    *,
    after: Iterable[ExceptionEntry],
) -> FrozenList[Issue]:
    return FrozenList(
        Issue(
            location=f"{EXCEPTIONS} ({entry.path}, {entry.rule})",
            message=message,
        )
        for entry in after
        if entry.count is not None
        and (message := risen(entry, count=entry.count, before=before))
    )
