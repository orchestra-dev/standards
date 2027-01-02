from ast import (
    AnnAssign,
    Assign,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Compare,
    Constant,
    Eq,
    In,
    Is,
    IsNot,
    List,
    Match,
    MatchAs,
    MatchOr,
    MatchValue,
    Module,
    Name,
    NotEq,
    NotIn,
    Set,
    Subscript,
    Tuple,
    compare,
    walk,
)
from typing import Final
lazy from ast import expr, pattern
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from checks.base.guidance import Guided, Topic
from checks.base.items import item_at
from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.consumers import related
from std.record import amend, to
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules import record_dependencies
from standards_python.rules.catalog import (
    DISPATCH_ON_A_KIND_FIELD,
    ENUM_MEMBER_SET,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
)
from standards_python.rules.collection_calls import called
from standards_python.rules.record_fields import typing_form
from standards_python.rules.source import (
    Finding,
    dotted,
    guided_finding,
    name_of,
)
lazy from standards_python.rules.record_dependencies import Dependency

DISPATCH: Final = "Branching on a record's kind field: the record's kind decides its fields and behaviour"
DISPATCH_GUIDANCE: Final = Guided(
    note=(
        "when the kind determines behaviour, match on distinct record"
        " variants such as `case Function():`. Keep independent labels"
        " as data and pass them through directly"
    ),
    topic=Topic.TYPES,
)
DISCRIMINATOR_GUIDANCE: Final = Guided(
    note=(
        "put the fields whose presence depends on the choice in separate record"
        " variants. Keep shared fields on the enclosing record. For independent"
        " settings, keep the closed choice and optional value together on one record."
        " Keep a fixed wire layout on a `@closed_record` and convert it at the boundary"
    ),
    topic=Topic.TYPES,
)
MEMBER_SET_GUIDANCE: Final = Guided(
    note=(
        "use a mapping for a lookup. When callers need the enum type,"
        " give each member a frozen record value with the classification,"
        " such as `language.value.family`. Use `@unique` to catch equal values."
        " For all members, iterate the enum"
    ),
    topic=Topic.TYPES,
)
SET_FACTORIES: Final = FrozenOrderedSet(
    ("builtins", "set"), ("builtins", "frozenset")
)
ITEM_SET: Final = ("std.collections", "FrozenOrderedSet")
ITEM_COLLECTIONS: Final = FrozenOrderedSet(
    ITEM_SET, ("std.collections", "FrozenList")
)
GUIDANCE: Final = FrozenOrderedDict.of({
    ENUM_MEMBER_SET: MEMBER_SET_GUIDANCE,
    DISPATCH_ON_A_KIND_FIELD: DISPATCH_GUIDANCE,
    RECORD_TAGGED_UNION_DISCRIMINATOR: DISCRIMINATOR_GUIDANCE,
})
MIN_LITERAL_VALUES: Final = 2
MIN_STR_NULLABLE_FIELDS: Final = 2
TAG_NAMES: Final = FrozenOrderedSet("kind", "type", "tag")
RECORD_DECORATORS: Final = FrozenOrderedSet(
    "record",
    "record.record",
    "std.record.record",
    "dataclass",
    "dataclasses.dataclass",
)

type Assignments = OrderedMapping[tuple[int, int], expr]


def kind_field(node: expr) -> bool:
    return isinstance(node, Attribute) and (
        node.attr in TAG_NAMES or node.attr.endswith("_kind")
    )


def member_owner(node: expr, *, kinds: SymbolKinds) -> SymbolFact | None:
    match node:
        case Attribute(value=base, attr=member):
            fact = kinds.resolve(base)
            if (
                fact is not None
                and fact.enum_members is not None
                and member in fact.enum_members
            ):
                return fact
        case _:
            pass
    return None


def set_owner(value: expr, *, kinds: SymbolKinds) -> SymbolFact | None:
    match value:
        case Set(elts=elements):
            pass
        case Call(
            args=[
                Tuple(elts=elements) | List(elts=elements) | Set(elts=elements)
            ],
            keywords=[],
        ) if called(value, kinds=kinds) in SET_FACTORIES:
            pass
        case Call(args=elements, keywords=[]) if (
            called(value, kinds=kinds) == ITEM_SET
        ):
            pass
        case _:
            return None
    match elements:
        case [Attribute(attr=name) as first, *others] if (
            (owner := member_owner(first, kinds=kinds)) is not None
            and any(name_of(other) != name for other in others)
            and all(
                member_owner(other, kinds=kinds) == owner for other in others
            )
        ):
            return owner
        case _:
            return None


def member_sets(
    tree: Module,
    *,
    kinds: SymbolKinds,
    files: OrderedSet[PurePath],
) -> Iterator[Finding]:
    for target, value in named_assignments(tree):
        owner = set_owner(value, kinds=kinds)
        if owner is None or owner.file not in files:
            continue
        finding = guided_finding(
            target,
            rule=ENUM_MEMBER_SET,
            message=f"`{target.id}` lists members of `{owner.name}` separately from the enum",
            guide=MEMBER_SET_GUIDANCE,
        )
        yield amend(finding, to(Finding, item=item_at((target.id,))))


def aggregate_members(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case (
            Tuple(elts=elements)
            | Set(elts=elements)
            | List(elts=elements)
            | Call(
                args=[
                    Tuple(elts=elements)
                    | Set(elts=elements)
                    | List(elts=elements)
                ]
            )
        ):
            return any(
                member_owner(element, kinds=kinds) is not None
                for element in elements
            )
        case Call(args=elements, keywords=[]) if (
            called(node, kinds=kinds) in ITEM_COLLECTIONS
        ):
            return any(
                member_owner(element, kinds=kinds) is not None
                for element in elements
            )
        case _:
            return False


def member_collection(
    node: expr,
    *,
    kinds: SymbolKinds,
    assignments: Assignments,
    path: PurePath,
) -> bool:
    match node:
        case Name():
            fact = kinds.resolve(node)
            if fact is None or fact.file != path:
                return False
            value = assignments.get((fact.line, fact.column))
            return value is not None and aggregate_members(value, kinds=kinds)
        case _:
            pass
    return isinstance(node, Tuple | Set | List) and aggregate_members(
        node, kinds=kinds
    )


def compare_dispatch(
    node: Compare,
    *,
    kinds: SymbolKinds,
    assignments: Assignments,
    path: PurePath,
) -> bool:
    match node:
        case Compare(
            left=left,
            ops=[Eq() | NotEq() | Is() | IsNot(), *_],
            comparators=[right, *_],
        ):
            return (
                kind_field(left)
                and member_owner(right, kinds=kinds) is not None
            )
        case Compare(
            left=left,
            ops=[In() | NotIn(), *_],
            comparators=[right, *_],
        ):
            return kind_field(left) and member_collection(
                right, kinds=kinds, assignments=assignments, path=path
            )
        case _:
            return False


def enum_pattern(node: pattern, *, kinds: SymbolKinds) -> bool:
    match node:
        case MatchValue(value=value):
            return member_owner(value, kinds=kinds) is not None
        case MatchOr(patterns=patterns):
            return any(enum_pattern(each, kinds=kinds) for each in patterns)
        case MatchAs(pattern=pattern() as inner):
            return enum_pattern(inner, kinds=kinds)
        case _:
            return False


def match_dispatch(node: Match, *, kinds: SymbolKinds) -> bool:
    return kind_field(node.subject) and any(
        enum_pattern(case.pattern, kinds=kinds) for case in node.cases
    )


def record_shape(node: ClassDef) -> bool:
    return not any(
        name_of(item) == "closed_record" for item in node.decorator_list
    ) and (
        any(
            dotted(item.func if isinstance(item, Call) else item)
            in RECORD_DECORATORS
            for item in node.decorator_list
        )
        or any(
            name_of(base) in {"BaseModel", "TypedDict"} for base in node.bases
        )
    )


def closed_tag(annotation: expr, *, value: expr, kinds: SymbolKinds) -> bool:
    match annotation:
        case Subscript(value=base, slice=Tuple(elts=values)):
            return (
                typing_form(kinds.resolve(base)) == "Literal"
                and len(values) >= MIN_LITERAL_VALUES
                and any(compare(item, value) for item in values)
            )
        case _:
            owner = member_owner(value, kinds=kinds)
            return owner is not None and owner == kinds.resolve(annotation)


def nullable(annotation: expr, *, kinds: SymbolKinds) -> bool:
    match annotation:
        case BinOp(op=BitOr(), left=left, right=right):
            return any(
                isinstance(side, Constant) and side.value is None
                for side in (left, right)
            )
        case Subscript(value=base):
            return typing_form(kinds.resolve(base)) == "Optional"
        case _:
            return False


def decides(
    fields: OrderedMapping[str, expr],
    *,
    guard: Dependency,
    kinds: SymbolKinds,
) -> bool:
    payload = fields.get(guard.payload)
    choice = fields.get(guard.choice)
    if payload is None or not nullable(payload, kinds=kinds):
        return False
    if choice is None:
        return False
    return closed_tag(choice, value=guard.value, kinds=kinds) or (
        guard.choice in TAG_NAMES
        and isinstance(guard.value, Constant)
        and isinstance(guard.value.value, str)
        and (fact := kinds.resolve(choice)) is not None
        and fact.module == "builtins"
        and fact.name == "str"
        and sum(
            nullable(annotation, kinds=kinds) for annotation in fields.values()
        )
        >= MIN_STR_NULLABLE_FIELDS
    )


def discriminator(
    node: ClassDef,
    *,
    kinds: SymbolKinds,
    guards: OrderedMapping[SymbolFact, FrozenOrderedSet[Dependency]],
) -> Dependency | None:
    owner = kinds.declared(node)
    if (
        owner is None
        or not (checks := guards.get(owner))
        or not record_shape(node)
    ):
        return None
    fields = FrozenOrderedDict.of_pairs(
        (field.target.id, field.annotation)
        for field in node.body
        if isinstance(field, AnnAssign) and isinstance(field.target, Name)
    )
    return next(
        (
            guard
            for guard in checks
            if decides(fields, guard=guard, kinds=kinds)
        ),
        None,
    )


def named_assignments(tree: Module) -> Iterator[tuple[Name, expr]]:
    return (
        (target, value)
        for node in tree.body
        for target, value in assigned_value(node)
        if isinstance(target, Name)
    )


def module_assignments(tree: Module) -> Assignments:
    return FrozenOrderedDict.of_pairs(
        ((target.lineno, target.col_offset), value)
        for target, value in named_assignments(tree)
    )


def assigned_value(node: object) -> Iterator[tuple[expr, expr]]:
    match node:
        case Assign(targets=targets, value=value):
            yield from ((target, value) for target in targets)
        case AnnAssign(target=target, value=expr() as value):
            yield target, value
        case _:
            pass


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    path: PurePath,
) -> Iterator[Finding]:
    assignments = module_assignments(tree)
    guards = record_dependencies.observed(tree, kinds=kinds) ^ related()
    for node in walk(tree):
        match node:
            case ClassDef() if guard := discriminator(
                node, kinds=kinds, guards=guards
            ):
                yield guided_finding(
                    node,
                    rule=RECORD_TAGGED_UNION_DISCRIMINATOR,
                    message=f"The check on line {guard.line} ties `{guard.choice}` to the presence of `{guard.payload}`",
                    guide=DISCRIMINATOR_GUIDANCE,
                )
                continue
            case Compare() if compare_dispatch(
                node, kinds=kinds, assignments=assignments, path=path
            ):
                pass
            case Match() if match_dispatch(node, kinds=kinds):
                pass
            case _:
                continue
        yield guided_finding(
            node,
            rule=DISPATCH_ON_A_KIND_FIELD,
            message=DISPATCH,
            guide=DISPATCH_GUIDANCE,
        )
