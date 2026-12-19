import re
from dataclasses import field
from enum import Enum, auto
from pathlib import PurePosixPath
from re import DOTALL, Pattern
from typing import Final, Protocol, final, override
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record, stateful
lazy from std.collections import OrderedSequence, OrderedSet

from checks.base.exceptions import (
    BASELINE,
    COMMENT,
    EXCEPTIONS,
    FLAKY,
    MARKDOWN,
    MODE,
    PARTS,
    RECORD_FORMAT,
    RULE_KEY,
    RULES,
    SHELL_SCRIPT,
    UNUSED,
    YAML_CONFIG,
    ExceptionEntry,
    Exceptions,
    Issue,
    RuleId,
    RuleKey,
)
from checks.base.package_json import MANIFEST
lazy from checks.base.globs import Glob

WORKFLOWS: Final = re.compile(r"workflows/[a-z0-9-]+(?:/SC\d+)?")
DRIFT: Final = re.compile(r"drift:.*", DOTALL)
UNPATHED: Final = FrozenOrderedSet(("drift", FLAKY))
NAMING: Final = FrozenOrderedSet((RULES, UNUSED))
KNIP_PATTERN: Final = re.compile(r"[*+\\(|{^$]")


class ExceptionPolicy(Enum):
    ALLOW = auto()
    FORBID = auto()


@final
@record
class Rule:
    kind: str
    statement: str
    exceptions: ExceptionPolicy = ExceptionPolicy.ALLOW

    def accepts(self, rule: str) -> bool:
        return rule == self.kind


@final
@stateful
class Family:
    kind: str
    statement: str
    pattern: Pattern[str]
    exceptions: ExceptionPolicy = ExceptionPolicy.ALLOW

    def _values(self) -> FrozenList[object]:
        return FrozenList((
            self.kind,
            self.statement,
            self.pattern,
            self.exceptions,
        ))

    @override
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Family):
            return self._values() == other._values()
        return NotImplemented

    @override
    def __hash__(self) -> int:
        return hash(self._values())

    def accepts(self, rule: str) -> bool:
        return self.pattern.fullmatch(rule) is not None


RULE_FAMILY: Final = Family(
    kind=RULES,
    statement="Code avoids the shapes the ast-grep rules ban.",
    pattern=RULE_KEY,
)


type Entry = Rule | Family


class Known(Protocol):
    @staticmethod
    def __call__(rule: str, /, *, defined: Iterable[RuleKey]) -> bool: ...


CORE: Final[FrozenList[Entry]] = FrozenList((
    Rule(kind=COMMENT, statement="Source files hold no comments."),
    Rule(
        kind=RECORD_FORMAT,
        statement="A record format is read and written typed.",
    ),
    Rule(
        kind=MODE,
        statement="A tracked file's execute bit matches its shebang.",
    ),
    Rule(
        kind=SHELL_SCRIPT,
        statement="A project's scripts are Python, not shell.",
    ),
    Rule(
        kind=YAML_CONFIG,
        statement="A project's configuration is TOML, not YAML.",
    ),
    Rule(
        kind=PARTS,
        statement="Every tracked source file belongs to a declared part.",
    ),
    Rule(
        kind=BASELINE,
        statement="A declared baseline moves only in its permitted direction.",
    ),
    Rule(
        kind=MARKDOWN,
        statement=(
            "A repository keeps only its few Markdown files, each within"
            " budget, and its agent skills' files under .agents/skills."
        ),
        exceptions=ExceptionPolicy.FORBID,
    ),
    Family(
        kind="workflows",
        statement="Workflows pass actionlint and the run-step rules.",
        pattern=WORKFLOWS,
    ),
    Family(
        kind="drift",
        statement="Shipped tool configuration equals the standards'.",
        pattern=DRIFT,
    ),
))


@final
@stateful
class Catalog:
    language: str
    entries: FrozenList[Entry]
    known: Known | None = None
    named: FrozenList[Glob] = field(default_factory=FrozenList)

    def entry(self, rule: str) -> Entry | None:
        return next(
            (entry for entry in self.entries if entry.accepts(rule)),
            None,
        )

    def kind(self, rule: str) -> str:
        found = self.entry(rule)
        return found.kind if found is not None else ""

    def exceptable(self, rule: str) -> bool:
        found = self.entry(rule)
        return found is not None and found.exceptions is ExceptionPolicy.ALLOW


def catalog(
    language: str,
    *,
    entries: Iterable[Entry],
    known: Known | None = None,
    named: Iterable[Glob] = (),
) -> Catalog:
    return Catalog(
        language=language,
        entries=CORE + FrozenList(entries),
        known=known,
        named=FrozenList(named),
    )


def supported_kind(
    catalog: Catalog,
    *,
    rule: str,
    defined: Iterable[RuleKey],
) -> str:
    kind = catalog.kind(rule)
    if catalog.known is not None:
        return kind if catalog.known(rule, defined=defined) else ""
    if kind == RULES and RuleKey(rule_id=RuleId(rule)) not in defined:
        return ""
    return kind


def rule_problem(
    catalog: Catalog,
    *,
    rule: str,
    defined: Iterable[RuleKey],
) -> str:
    language = catalog.language
    if not supported_kind(catalog, rule=rule, defined=defined):
        return (
            f"unknown rule for {language}; fix: name a rule the {language}"
            " checks print, or remove the entry"
        )
    if not catalog.exceptable(rule):
        return (
            "names a rule no exception can cover; fix: change the code to"
            " pass the rule, and remove the entry"
        )
    return ""


def names_problem(
    catalog: Catalog,
    *,
    entry: ExceptionEntry,
    matched: Iterable[str],
) -> str:
    if not entry.names:
        return ""
    if catalog.kind(entry.rule) not in NAMING:
        return (
            "names items, but only ast-grep rules and `unused` name the item"
            " of a finding; fix: remove `names`"
        )
    other = next(
        (
            path
            for path in map(PurePosixPath, matched)
            if not any(glob.matches(path) for glob in catalog.named)
        ),
        None,
    )
    if entry.rule == UNUSED and other is not None:
        return (
            f"names items, but `unused` names no item in `{other}`; fix:"
            " narrow the path to files whose `unused` findings name an item,"
            " or remove `names`"
        )
    return ""


def count_problem(catalog: Catalog, *, entry: ExceptionEntry) -> str:
    if entry.count is None or catalog.kind(entry.rule) == RULES:
        return ""
    return (
        "counts findings, but only ast-grep rules count their findings"
        " against a row; fix: remove `count`"
    )


def manifest_problem(
    entry: ExceptionEntry,
    *,
    matched: OrderedSequence[str],
) -> str:
    if not (entry.binaries or entry.dependencies):
        return ""
    if entry.rule != UNUSED:
        return (
            "lists binaries or dependencies, which only `unused` reads; fix:"
            " remove `binaries` and `dependencies`"
        )
    if FrozenList(matched) != (str(entry.path),) or (
        PurePosixPath(str(entry.path)).name != MANIFEST
    ):
        covered = ", ".join(f"`{file}`" for file in matched)
        return (
            "lists a package.json's binaries and dependencies, which knip"
            f" ignores in one workspace, and its path covers {covered}; fix:"
            " point the path at one package.json"
        )
    pattern = next(
        (
            name
            for name in (*entry.binaries, *entry.dependencies)
            if KNIP_PATTERN.search(name)
        ),
        None,
    )
    if pattern is not None:
        return (
            f"lists `{pattern}`, which knip reads as a pattern; fix: name the"
            " binary or dependency exactly"
        )
    return ""


def listing_problem(
    catalog: Catalog,
    *,
    entry: ExceptionEntry,
    matched: OrderedSequence[str],
) -> str:
    return (
        names_problem(catalog, entry=entry, matched=matched)
        or count_problem(catalog, entry=entry)
        or manifest_problem(entry, matched=matched)
    )


def invalidity(
    catalog: Catalog,
    *,
    entry: ExceptionEntry,
    files: Iterable[str],
    attributes: OrderedSet[tuple[str, str]],
    defined: OrderedSet[RuleKey],
) -> str:
    if problem := rule_problem(catalog, rule=entry.rule, defined=defined):
        return problem
    rule_kind = catalog.kind(entry.rule)
    matched = FrozenList(
        file for file in files if entry.path.matches(PurePosixPath(file))
    )
    if rule_kind not in UNPATHED and not matched:
        return (
            "path matches no tracked file; fix: point the path at a tracked"
            " file, or remove the entry"
        )
    if problem := listing_problem(catalog, entry=entry, matched=matched):
        return problem
    if rule_kind == "attribute" and not any(
        (file, entry.rule) in attributes for file in matched
    ):
        return "no matching #[expect] attribute; fix: remove the entry"
    return ""


def validate(
    catalog: Catalog,
    *,
    exceptions: Exceptions,
    files: Iterable[str],
    attributes: Iterable[tuple[str, str]],
    defined: Iterable[RuleKey] = (),
) -> FrozenList[Issue]:
    tracked = FrozenList(files)
    expected = FrozenOrderedSet(attributes)
    rules = FrozenOrderedSet(defined)
    return exceptions.problems + FrozenList(
        Issue(
            location=f"{EXCEPTIONS} ({entry.path}, {entry.rule})",
            message=message,
        )
        for entry in exceptions.entries
        if (
            message := invalidity(
                catalog,
                entry=entry,
                files=tracked,
                attributes=expected,
                defined=rules,
            )
        )
    )
