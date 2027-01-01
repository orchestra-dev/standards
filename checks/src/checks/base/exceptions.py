import re
from pathlib import PurePosixPath
from typing import Final, NewType, final
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, field, record, stateful, to
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from checks.base.globs import Glob, InvalidGlob, parse_glob
from checks.base.items import listed
from checks.base.modules import module_name, within
from checks.base.schema import Records, Schema, Wanted, decoded
from checks.base.sides import SIDES
lazy from checks.base.comments import Source
lazy from checks.base.items import FindingItem
lazy from checks.base.sides import Side

EXCEPTIONS: Final = PurePosixPath("exceptions.toml")
COUNT: Final = "count"
ALLOWANCE: Final = "allowance"
FIELDS: Final = FrozenOrderedSet(("path", "rule", "reason", COUNT, ALLOWANCE))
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
BASELINE: Final = "baseline"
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
    BASELINE,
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
    match found:
        case str():
            other = read_python_key(found)
        case _:
            other = found
    match key, other:
        case StructureKey(), StructureKey():
            return key.covers(other)
        case _:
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
    match found:
        case str() if PURITY.fullmatch(excepted):
            return purity_covers(excepted, found=found)
        case _:
            return excepted == found


@final
@record
class BaselineRationale:
    document: str
    row: str


@final
@record
class BaselineAllowance:
    key: FrozenList[str]
    before: int
    after: int
    rationale: BaselineRationale | None = None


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
    allowance: BaselineAllowance | None = None

    def whole_path(self) -> bool:
        return not (self.names or self.binaries or self.dependencies)

    def covers(
        self,
        rule: ExceptionKey,
        *,
        path: PurePosixPath,
        item: FindingItem,
    ) -> bool:
        return (
            rule_covers(self.rule, found=rule)
            and self.path.matches(path)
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
        path: PurePosixPath,
        item: FindingItem,
    ) -> bool:
        return any(
            rule_covers(skipped, found=rule) for skipped in self.skipped
        ) or any(
            entry.covers(rule, path=path, item=item) for entry in self.entries
        )

    def paths(self, rule: str) -> Iterator[Glob]:
        return (
            entry.path
            for entry in self.entries
            if rule_covers(entry.rule, found=rule)
        )


@final
@stateful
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
            location=EXCEPTIONS.as_posix(),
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
            location=EXCEPTIONS.as_posix(),
            message=(
                f"{where} needs `{key}` as a list of the package.json's {key}"
                f" such as `wasm-pack`; fix: give each as a non-empty string,"
                f" or remove `{key}`"
            ),
        ),
    )


def invalid_path(where: str, *, glob: InvalidGlob) -> Issue:
    return Issue(
        location=EXCEPTIONS.as_posix(),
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


def table_count(value: int | None) -> int | UnreadCount:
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
                    location=EXCEPTIONS.as_posix(),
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
    allowance: BaselineAllowance | UnreadAllowance | None = None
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


@final
@record
class UnreadAllowance: ...


def baseline_allowance_problem(
    table: ExceptionTable,
    *,
    entry: ExceptionEntry,
) -> str:
    if entry.rule != BASELINE:
        return (
            "only `baseline` reads `allowance`; fix: remove it"
            if table.allowance is not None
            else ""
        )
    if (
        table.names is not None
        or table.binaries is not None
        or table.dependencies is not None
        or table.count is not None
    ):
        return "uses `allowance` to scope the baseline exception; fix: remove `names`, `binaries`, `dependencies` and `count`"
    match table.allowance:
        case BaselineAllowance(key=key) if key and all(key):
            return ""
        case _:
            return "needs an `allowance`; fix: give its `key` as a list of TOML key segments and integer `before` and `after` values"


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
                    location=EXCEPTIONS.as_posix(),
                    message=(
                        f"{where} has unknown keys: {keys}; fix: remove them,"
                        " leaving only path, rule, reason, count, names,"
                        " binaries, dependencies and allowance"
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
                    location=EXCEPTIONS.as_posix(),
                    message=(
                        f"{where} needs a path, a rule and a reason; fix: give"
                        " it a non-empty `path`, `rule` and `reason`"
                    ),
                ),
            )


@do
def parse_entry(
    index: int,
    *,
    entry: ExceptionTable | None,
) -> Steps[ExceptionEntry, Issue]:
    table = entry or ExceptionTable()
    where = f"exception {index + 1}"
    bare = yield from required(where, table=table)
    if problem := baseline_allowance_problem(table, entry=bare):
        yield from Err(
            Issue(
                location=EXCEPTIONS.as_posix(),
                message=f"{where} {problem}",
                rule=BASELINE if bare.rule == BASELINE else "",
            )
        )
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
    named, binary, dependency = yield from collected((
        names,
        binaries,
        dependencies,
    ))
    count = yield from parse_count(where, count=table.count)
    return amend(
        bare,
        to(
            ExceptionEntry,
            names=named,
            binaries=binary,
            dependencies=dependency,
            count=count,
            allowance=table.allowance
            if isinstance(table.allowance, BaselineAllowance)
            else None,
        ),
    )


EXCEPTION_DOCUMENT: Final[Schema[ExceptionsFile]] = Schema(
    name="ExceptionDocument",
)


def load(document: Result[ExceptionsFile, Malformed] | None) -> Exceptions:
    match document:
        case Err():
            problem = Issue(
                location=EXCEPTIONS.as_posix(),
                message=f"invalid TOML: {document.error.message}; fix: correct the TOML where the error points",
            )
            return Exceptions(
                entries=FrozenList(), problems=FrozenList((problem,))
            )
        case Ok(data):
            pass
        case None:
            data = ExceptionsFile()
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
            location=EXCEPTIONS.as_posix(),
            message=f"unknown table `{key}`; fix: remove it",
        )
        for key in data.unknown
    )
    return Exceptions(
        entries=entries,
        problems=problems + unknown + FrozenList(repeated(entries)),
    )


def repeated(entries: Iterable[ExceptionEntry]) -> Iterator[Issue]:
    rules = FrozenList(
        entry.rule
        for entry in entries
        if entry.count is None and entry.allowance is None
    )
    return (
        Issue(
            location=EXCEPTIONS.as_posix(),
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
) -> Iterator[ExceptionEntry]:
    return (
        entry
        for entry in entries
        if not entry.whole_path() and entry.rule == UNUSED
    )


def mixed_unused(
    entries: Iterable[ExceptionEntry],
    *,
    sided: OrderedSequence[tuple[PurePosixPath, Side]],
) -> bool:
    return any(
        len(
            FrozenOrderedSet(
                side for path, side in sided if entry.path.matches(path)
            ),
        )
        == len(SIDES)
        for entry in entries
        if entry.rule == UNUSED and entry.whole_path()
    )


def rule_files(
    folders: OrderedSequence[str],
    *,
    banned: OrderedSequence[str],
) -> OrderedMapping[str, RuleKey]:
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
    files: OrderedMapping[str, RuleKey],
    *,
    texts: OrderedMapping[str, str],
) -> Iterator[Wanted]:
    return (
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
    files: OrderedMapping[str, RuleKey],
    *,
    texts: OrderedMapping[str, str],
    records: Records,
) -> OrderedSet[RuleKey]:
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
    before: OrderedSequence[ExceptionEntry],
    *,
    after: Iterable[ExceptionEntry],
) -> Iterator[Issue]:
    return (
        Issue(
            location=f"{EXCEPTIONS} ({entry.path}, {entry.rule})",
            message=message,
        )
        for entry in after
        if entry.count is not None
        and (message := risen(entry, count=entry.count, before=before))
    )
