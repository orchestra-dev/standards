from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from checks.base.exceptions import (
    ExceptionEntry,
    ExceptionTable,
    parse_entry,
    table_path,
    trimmed,
)
from checks.base.globs import ANY_DEPTH, SEPARATOR, Glob
from checks.base.values import (
    Failed,
    Finding,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
)
from checks.plan.command_checks import relative_path
from checks.plan.parts import Part, PartTable, parse_part
from checks.plan.units import named
from hypothesis import strategies
from librarian.core import keys
from librarian.core.digests import content_digest
from librarian.core.keys import Version
from librarian.core.symbols import (
    MODULE,
    Function,
    Name,
    Position,
    Span,
    SymbolId,
)
from librarian.core.tree import ROOT, RepoPath, Segment, classify, parse_path
from librarian.core.units import (
    Check,
    Composed,
    EveryMutation,
    InFile,
    InPart,
    Interface,
    Local,
    Mutant,
    NamedTest,
    Recorded,
    RuleId,
    RuleTool,
    Subject,
    TestCase,
    Tool,
    ToolName,
    Unit,
    Whole,
)
from librarian.core.verification import ScopeName
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.result import Ok
from std.testing import register_strategies

SEGMENTS: Final = 4
SEGMENT: Final = strategies.text(
    strategies.characters(
        exclude_characters="/\\\0", exclude_categories=("Cs",)
    ),
    min_size=1,
    max_size=8,
)
REPO_SEGMENT: Final = strategies.text(
    strategies.characters(exclude_characters="\0", exclude_categories=("Cs",)),
    min_size=1,
    max_size=8,
)
IDENTIFIER: Final = strategies.from_regex(
    r"[A-Za-z_][A-Za-z0-9_]{0,7}", fullmatch=True
)


def joined(segments: Iterable[str]) -> str:
    return SEPARATOR.join(segments)


def decoded_path(text: str) -> strategies.SearchStrategy[RepoPath]:
    match parse_path(text):
        case RepoPath() as path:
            return strategies.just(path)
        case _:
            return strategies.nothing()


def decoded_entry(
    table: ExceptionTable,
) -> strategies.SearchStrategy[ExceptionEntry]:
    match parse_entry(0, entry=table):
        case Ok(value=value):
            return strategies.just(value)
        case _:
            return strategies.nothing()


def posix_path(path: RepoPath) -> PurePosixPath:
    return PurePosixPath(str(path))


def listed(texts: Iterable[str]) -> FrozenList[str]:
    return FrozenList.of(texts)


def optional_list(
    items: strategies.SearchStrategy[str],
) -> strategies.SearchStrategy[FrozenList[str] | None]:
    return strategies.none() | strategies.lists(
        items, min_size=1, max_size=3
    ).map(listed)


FILE_PATHS: Final = (
    strategies
    .lists(REPO_SEGMENT, min_size=1, max_size=SEGMENTS)
    .map(joined)
    .flatmap(decoded_path)
)
REPO_PATHS: Final = strategies.just(ROOT) | FILE_PATHS
GLOB_TEXT: Final = strategies.lists(
    SEGMENT | strategies.just(ANY_DEPTH), min_size=1, max_size=SEGMENTS
).map(joined)


def decoded_glob(text: str) -> strategies.SearchStrategy[Glob]:
    match table_path(text):
        case Glob() as glob:
            return strategies.just(glob)
        case _:
            return strategies.nothing()


GLOBS: Final = GLOB_TEXT.flatmap(decoded_glob)
FINDINGS: Final = strategies.builds(
    Finding,
    rule=strategies.text(min_size=1, max_size=12),
    message=strategies.text(max_size=20),
    path=strategies.none() | FILE_PATHS.map(posix_path),
    line=strategies.none() | strategies.integers(min_value=1),
)
ITEM_NAMES: Final = strategies.lists(IDENTIFIER, min_size=1, max_size=3).map(
    ".".join
)
EXCEPTION_TABLES: Final = strategies.builds(
    ExceptionTable,
    path=GLOBS,
    rule=strategies.text(min_size=1, max_size=12).map(trimmed),
    reason=strategies.text(min_size=1, max_size=20).map(trimmed),
    names=optional_list(ITEM_NAMES),
    binaries=optional_list(SEGMENT),
    dependencies=optional_list(SEGMENT),
    count=strategies.none() | strategies.integers(min_value=1),
)
EXCEPTION_ENTRIES: Final = EXCEPTION_TABLES.flatmap(decoded_entry)


CHECK_NAMES: Final = strategies.from_regex(
    r"[a-z][a-z0-9-]{0,7}", fullmatch=True
)


def decoded_part_path(
    path: RepoPath,
) -> strategies.SearchStrategy[PurePosixPath]:
    match relative_path(posix_path(path).as_posix()):
        case PurePosixPath() as folder:
            return strategies.just(folder)
        case _:
            return strategies.nothing()


PARTS: Final = strategies.builds(
    PartTable,
    path=REPO_PATHS.flatmap(decoded_part_path),
    language=strategies.sampled_from(("python", "rust", "typescript")),
    checks=optional_list(CHECK_NAMES),
    test_env=optional_list(IDENTIFIER),
    test_file_variables=optional_list(IDENTIFIER),
    test_trees=optional_list(IDENTIFIER),
).map(parse_part)


def function(name: str, *, path: RepoPath) -> Function:
    start = Position(line=1, column=0)
    end = Position(line=2, column=0)
    source = content_digest(name.encode())
    return Function(
        id=SymbolId(path=path, qualname=MODULE.child(Name(name))),
        parent=None,
        span=Span(start=start, end=end),
        name_at=start,
        signature=source,
        body=source,
    )


def named_test_path(name: str) -> RepoPath:
    return ROOT.child(Segment("tests")).child(Segment(f"test_{name}.py"))


def named_test_name(name: str) -> str:
    return f"test_{name}"


TEST_PATHS: Final = IDENTIFIER.map(named_test_path)
TEST_NAMES: Final = IDENTIFIER.map(named_test_name)
FUNCTIONS: Final = strategies.builds(function, TEST_NAMES, path=TEST_PATHS)
PART_KEYS: Final = strategies.builds(keys.Part, path=REPO_PATHS)
SUBJECT_FILES: Final = FILE_PATHS.map(classify)
TEST_FILES: Final = TEST_PATHS.map(classify)
MUTATIONS: Final = strategies.builds(EveryMutation)
SUBJECTS: Final = strategies.one_of(
    strategies.builds(Whole),
    strategies.builds(InPart, part=PART_KEYS),
    strategies.builds(InFile, file=SUBJECT_FILES),
    strategies.builds(NamedTest, file=TEST_FILES, name=TEST_NAMES),
    strategies.builds(
        TestCase, test=FUNCTIONS, case=strategies.none() | IDENTIFIER
    ),
    strategies.builds(Mutant, symbol=FUNCTIONS, mutation=MUTATIONS),
)
SCOPES: Final = SUBJECTS.map(named)


def unit(subject: Subject, *, name: str) -> Unit:
    tool = Tool(name=ToolName(name), version=Version("1"))
    rule = RuleTool(id=RuleId(name))
    shape = Check(tool=tool, rule=rule, config=FrozenList(), reach=Local())
    match subject:
        case TestCase() | NamedTest():
            reach = Recorded()
        case Mutant():
            reach = Composed(by=shape)
        case InFile():
            reach = Interface()
        case _:
            reach = Local()
    check = Check(tool=tool, rule=rule, config=FrozenList(), reach=reach)
    return Unit(check=check, subject=subject)


UNITS: Final = strategies.builds(unit, SUBJECTS, name=CHECK_NAMES)
REASONS: Final = strategies.builds(
    Reason,
    text=strategies.text(min_size=1, max_size=32),
    fix=strategies.none() | strategies.text(min_size=1, max_size=32),
)
STATUSES: Final = strategies.one_of(
    strategies.builds(Passed),
    strategies.builds(Flaky),
    strategies.builds(Skipped, reason=REASONS),
    strategies.builds(Failed, reason=REASONS),
)
VERDICTS: Final = strategies.builds(Verdict, status=STATUSES)


def failed_verdict(
    scope: ScopeName,
    *,
    findings: OrderedSequence[Finding],
) -> Verdict:
    collected = FrozenList.of(findings)
    return Verdict(
        status=Failed(),
        findings=collected,
        owned=FrozenOrderedDict.of({scope: collected}),
    )


def register() -> None:
    register_strategies()
    strategies.register_type_strategy(RepoPath, REPO_PATHS)
    strategies.register_type_strategy(Finding, FINDINGS)
    strategies.register_type_strategy(ExceptionEntry, EXCEPTION_ENTRIES)
    strategies.register_type_strategy(Glob, GLOBS)
    strategies.register_type_strategy(Part, PARTS)
    strategies.register_type_strategy(Subject, SUBJECTS)
    strategies.register_type_strategy(Unit, UNITS)
    strategies.register_type_strategy(
        Verdict,
        VERDICTS
        | strategies.builds(
            failed_verdict,
            SCOPES,
            findings=strategies.from_type(FrozenList[Finding]).filter(bool),
        ),
    )
