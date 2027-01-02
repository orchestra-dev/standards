from ast import (
    Assign,
    Attribute,
    Call,
    ClassDef,
    Constant,
    Expr,
    Match,
    MatchAs,
    MatchValue,
    Name,
    Return,
    dump,
    match_case,
    walk,
)
from enum import Enum
from itertools import chain
from typing import Final, final
lazy from ast import Module, expr, stmt
lazy from collections.abc import Callable, Iterator
lazy from pathlib import PurePath

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import SymbolFact
from librarian.core.symbols import SymbolKind
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_python.rules.catalog import MATCH_STRING_DISPATCH
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "use a `{name: handler}` table for string keys. Keep the original"
        " matching path for possible non-string inputs. Preserve the fallback"
        " or fall-through for unknown keys. Call the handler outside any"
        " lookup error handler"
    ),
    topic=Topic.CONTROL_FLOW,
)
GUIDANCE: Final = FrozenOrderedDict.of({MATCH_STRING_DISPATCH: GUIDE})
MIN_HANDLERS: Final = 2

type EnumKeys = OrderedMapping[Member, str]
type ReadEnumKeys = Callable[[PurePath], EnumKeys]


@final
@record
class Member:
    line: int
    column: int
    name: str


class ArmEffect(Enum):
    RETURN = "return"
    DISCARD = "discard"


@final
@record
class Arm:
    key: str
    handler: SymbolFact | str
    effect: ArmEffect
    arguments: FrozenList[str]


def enum_factory(node: expr, *, name: str, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(node)
    return fact is not None and (fact.module, fact.name) == ("enum", name)


def member_value(value: expr, *, name: str, kinds: SymbolKinds) -> str | None:
    match value:
        case Constant(value=str() as key):
            return key
        case Call(func=func, args=[], keywords=[]) if enum_factory(
            func, name="auto", kinds=kinds
        ):
            return name.lower()
        case _:
            return None


def plain_enum_assignment(node: stmt) -> bool:
    match node:
        case Assign(targets=[Name(id=name)]):
            return not name.startswith("_")
        case _:
            return False


def enum_members(
    node: ClassDef,
    *,
    kinds: SymbolKinds,
) -> Iterator[tuple[Member, str]]:
    match node.bases:
        case [base] if (
            not node.decorator_list
            and not node.keywords
            and enum_factory(base, name="StrEnum", kinds=kinds)
        ):
            if not all(plain_enum_assignment(item) for item in node.body):
                return
            for assignment in node.body:
                match assignment:
                    case Assign(targets=[Name(id=name)], value=value) if (
                        key := member_value(value, name=name, kinds=kinds)
                    ) is not None:
                        yield (
                            Member(
                                line=node.lineno,
                                column=node.col_offset,
                                name=name,
                            ),
                            key,
                        )
                    case _:
                        pass
        case _:
            return


def enum_keys_in(tree: Module, *, kinds: SymbolKinds) -> EnumKeys:
    return FrozenOrderedDict.of_pairs(
        member
        for node in walk(tree)
        if isinstance(node, ClassDef)
        for member in enum_members(node, kinds=kinds)
    )


def string_key(
    case: match_case,
    *,
    kinds: SymbolKinds,
    enum_keys: ReadEnumKeys,
) -> str | None:
    match case.pattern:
        case MatchValue(value=Constant(value=str() as key)):
            return key
        case MatchValue(value=Attribute(value=base, attr=name)):
            fact = kinds.resolve(base)
            if (
                fact is not None
                and fact.enum_members is not None
                and name in fact.enum_members
            ):
                return enum_keys(fact.file).get(
                    Member(line=fact.line, column=fact.column, name=name)
                )
        case _:
            pass
    return None


def handler_of(node: expr, *, kinds: SymbolKinds) -> SymbolFact | str | None:
    match kinds.resolve(node):
        case SymbolFact(kind=SymbolKind.FUNCTION) as handler:
            return handler
        case None if isinstance(node, Name):
            return node.id
        case _:
            return None


def arm_of(
    case: match_case,
    *,
    kinds: SymbolKinds,
    enum_keys: ReadEnumKeys,
) -> Arm | None:
    match case.body:
        case [
            (
                Return(value=Call() as call) | Expr(value=Call() as call)
            ) as statement
        ] if (
            (key := string_key(case, kinds=kinds, enum_keys=enum_keys))
            is not None
            and (handler := handler_of(call.func, kinds=kinds)) is not None
            and all(isinstance(arg, Name | Constant) for arg in call.args)
            and all(
                kw.arg is not None and isinstance(kw.value, Name | Constant)
                for kw in call.keywords
            )
        ):
            return Arm(
                key=key,
                handler=handler,
                effect=(
                    ArmEffect.RETURN
                    if isinstance(statement, Return)
                    else ArmEffect.DISCARD
                ),
                arguments=FrozenList.of(
                    dump(argument)
                    for argument in chain(call.args, call.keywords)
                ),
            )
        case _:
            return None


def explicit_cases(node: Match) -> OrderedSequence[match_case]:
    match node.cases:
        case [*cases, match_case(pattern=MatchAs(pattern=None, name=None))]:
            return FrozenList.of(cases)
        case _:
            return FrozenList.of(node.cases)


def table_dispatch(
    node: Match,
    *,
    kinds: SymbolKinds,
    enum_keys: ReadEnumKeys,
) -> bool:
    if any(case.guard is not None for case in node.cases):
        return False
    cases = explicit_cases(node)
    if len(cases) < MIN_HANDLERS:
        return False
    arms = FrozenList.of(
        arm
        for case in cases
        if (arm := arm_of(case, kinds=kinds, enum_keys=enum_keys)) is not None
    )
    return (
        len(arms) == len(cases)
        and len(FrozenOrderedSet.of(arm.key for arm in arms)) == len(arms)
        and len(FrozenOrderedSet.of(arm.handler for arm in arms)) == len(arms)
        and len(
            FrozenOrderedSet.of((arm.effect, arm.arguments) for arm in arms)
        )
        == 1
    )


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    enum_keys: ReadEnumKeys,
) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Match() if table_dispatch(
                node, kinds=kinds, enum_keys=enum_keys
            ):
                yield guided_finding(
                    node,
                    rule=MATCH_STRING_DISPATCH,
                    message="A string match selects distinct handlers and forwards the same arguments",
                    guide=GUIDE,
                )
            case _:
                pass
