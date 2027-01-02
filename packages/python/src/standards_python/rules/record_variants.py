from ast import (
    AnnAssign,
    Attribute,
    Call,
    ClassDef,
    Compare,
    Constant,
    Eq,
    Expr,
    If,
    IfExp,
    Is,
    IsNot,
    Match,
    MatchAs,
    MatchSingleton,
    MatchValue,
    Name,
    NotEq,
    Return,
    compare,
    match_case,
    walk,
)
from itertools import zip_longest
from typing import Final
lazy from ast import AST, Module, expr, keyword, stmt
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePath

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import IDENTICAL_RECORD_BRANCHES
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "keep the shared fields on one record and carry the choice as a typed"
        " label. Use separate variants when the choice changes the data"
        " or behaviour"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({IDENTICAL_RECORD_BRANCHES: GUIDE})
FINAL: Final = FrozenOrderedSet("typing.final", "typing_extensions.final")
UNREACHABLE: Final = FrozenOrderedSet(
    "typing.assert_never", "typing_extensions.assert_never"
)

type Choice = Match | If | IfExp


def label_test(node: expr) -> bool:
    match node:
        case Compare(
            left=Name() | Attribute(),
            ops=[Eq() | NotEq() | Is() | IsNot()],
            comparators=[Constant() | Attribute()],
        ):
            return True
        case _:
            return False


def unreachable(case: match_case, *, kinds: SymbolKinds) -> bool:
    match case:
        case match_case(
            pattern=MatchAs(pattern=None, name=None),
            guard=None,
            body=[Expr(value=Call(func=target))],
        ):
            return qualified(kinds.resolve(target)) in UNREACHABLE
        case _:
            return False


def returned(body: Iterable[stmt]) -> Call | None:
    match FrozenList.of(body):
        case [Return(value=Call() as call)]:
            return call
        case _:
            return None


def from_cases(node: Match, *, kinds: SymbolKinds) -> Iterator[Call | None]:
    for case in node.cases:
        if unreachable(case, kinds=kinds):
            continue
        match case:
            case match_case(
                pattern=MatchValue()
                | MatchSingleton()
                | MatchAs(pattern=None, name=None),
                guard=None,
            ):
                yield returned(case.body)
            case _:
                yield None


def alternatives(node: Choice, *, kinds: SymbolKinds) -> Iterator[Call | None]:
    match node:
        case Match(subject=Name() | Attribute()):
            yield from from_cases(node, kinds=kinds)
        case If() if label_test(node.test):
            yield returned(node.body)
            yield returned(node.orelse)
        case IfExp(body=Call() as yes, orelse=Call() as no) if label_test(
            node.test
        ):
            yield yes
            yield no
        case _:
            return


def forwarded(value: expr) -> bool:
    match value:
        case Name() | Constant():
            return True
        case Attribute(value=owner):
            return forwarded(owner)
        case _:
            return False


def same_nodes(left: Iterable[AST], right: Iterable[AST]) -> bool:
    return all(
        a is not None and b is not None and compare(a, b)
        for a, b in zip_longest(left, right)
    )


def reordered(first: Call, other: Call) -> bool:
    return all(
        isinstance(item.value, Name | Constant)
        for call in (first, other)
        for item in call.keywords
    ) and same_nodes(
        sorted(first.keywords, key=keyword_name),
        sorted(other.keywords, key=keyword_name),
    )


def same_values(first: Call, other: Call) -> bool:
    return (
        arguments(other)
        and same_nodes(first.args, other.args)
        and (
            same_nodes(first.keywords, other.keywords)
            or reordered(first, other)
        )
    )


def keyword_name(item: keyword) -> str:
    return item.arg or ""


def plain_record(
    node: ClassDef,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> bool:
    if node.bases or node.keywords or node.type_params or node.col_offset:
        return False
    decorators = FrozenList.of(
        qualified(kinds.resolve(decorator, module=owner.module))
        for decorator in node.decorator_list
    )
    return FrozenList.of(name for name in decorators if name not in FINAL) == (
        "std.record.record",
    ) and all(isinstance(field, AnnAssign) for field in node.body)


def definition(fact: SymbolFact, *, kinds: SymbolKinds) -> ClassDef | None:
    match kinds.definition(fact):
        case Defined(node=ClassDef() as node) if plain_record(
            node, owner=fact, kinds=kinds
        ):
            return node
        case _:
            return None


def same_records(
    records: OrderedSet[SymbolFact],
    *,
    kinds: SymbolKinds,
) -> bool:
    match FrozenList.of(records):
        case [first, second, *rest]:
            others = (second, *rest)
        case _:
            return False
    original = definition(first, kinds=kinds)
    return original is not None and all(
        fact.file == first.file
        and (candidate := definition(fact, kinds=kinds)) is not None
        and same_nodes(original.body, candidate.body)
        and same_nodes(original.decorator_list, candidate.decorator_list)
        for fact in others
    )


def arguments(call: Call) -> bool:
    return (
        bool(call.args or call.keywords)
        and all(map(forwarded, call.args))
        and all(
            item.arg is not None and forwarded(item.value)
            for item in call.keywords
        )
    )


def variants(
    node: Choice,
    *,
    kinds: SymbolKinds,
    files: OrderedSet[PurePath],
) -> FrozenOrderedSet[SymbolFact]:
    calls = FrozenList.of(alternatives(node, kinds=kinds))
    match calls:
        case [Call() as first, _, *_] if arguments(first):
            pass
        case _:
            return FrozenOrderedSet()
    matching = (
        call.func
        for call in calls
        if call is not None and same_values(first, call)
    )
    records = FrozenList.of(
        fact
        for target in matching
        if (fact := kinds.resolve(target)) is not None and fact.file in files
    )
    return (
        FrozenOrderedSet.of(records)
        if len(records) == len(calls)
        else FrozenOrderedSet()
    )


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    files: OrderedSet[PurePath],
) -> Iterator[Finding]:
    choices = (
        node for node in walk(tree) if isinstance(node, Match | If | IfExp)
    )
    for node in choices:
        records = variants(node, kinds=kinds, files=files)
        if not same_records(records, kinds=kinds):
            continue
        names = ", ".join(f"`{record.name}`" for record in records)
        yield guided_finding(
            node,
            rule=IDENTICAL_RECORD_BRANCHES,
            message=f"The choice constructs {names} with identical fields and values",
            guide=GUIDE,
        )
