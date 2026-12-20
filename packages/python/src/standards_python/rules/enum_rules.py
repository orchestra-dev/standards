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
    walk,
)
from dataclasses import replace
from typing import Final
lazy from ast import expr, pattern
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from checks.base.guidance import Guided, Topic
from checks.base.items import item_at
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import (
    DISPATCH_ON_A_KIND_FIELD,
    ENUM_MEMBER_SET,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
)
from standards_python.rules.collection_calls import called
from standards_python.rules.source import (
    Finding,
    dotted,
    guided_finding,
    name_of,
)

DISPATCH: Final = "Branching on a record's kind field: the record's kind decides its fields and behaviour"
DISCRIMINATOR: Final = (
    "A record with a kind tag beside `X | None` fields holds several shapes in one,"
    " and its kind decides which fields are set"
)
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
        "put only the fields that depend on the choice in separate record"
        " variants. Keep shared fields on the enclosing record."
        " A `kind`, `type` or `tag`"
        " field annotated with `str` needs two nullable fields beside it."
        " An enum or a `Literal` of two or more values needs one."
        " A `@closed_record` class keeps the layout its wire format fixes,"
        " so convert it to and from the per-kind records at one seam"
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
SET_FACTORIES: Final = FrozenOrderedSet((
    ("builtins", "set"),
    ("builtins", "frozenset"),
    ("std.collections", "FrozenOrderedSet"),
))
GUIDANCE: Final = FrozenOrderedDict.of({
    ENUM_MEMBER_SET: MEMBER_SET_GUIDANCE,
    DISPATCH_ON_A_KIND_FIELD: DISPATCH_GUIDANCE,
    RECORD_TAGGED_UNION_DISCRIMINATOR: DISCRIMINATOR_GUIDANCE,
})
MIN_LITERAL_VALUES: Final = 2
MIN_STR_NULLABLE_FIELDS: Final = 2
TAG_NAMES: Final = FrozenOrderedSet(("kind", "type", "tag"))
RECORD_DECORATORS: Final = FrozenOrderedSet((
    "record",
    "record.record",
    "std.record.record",
    "dataclass",
    "dataclasses.dataclass",
))
TYPE_MODULES: Final = FrozenOrderedSet(("typing", "typing_extensions"))

type Assignments = OrderedMapping[tuple[int, int], expr]


def kind_field(node: expr) -> bool:
    return isinstance(node, Attribute) and (
        node.attr in TAG_NAMES or node.attr.endswith("_kind")
    )


def enum_type(node: expr, *, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(node)
    return fact is not None and fact.enum_members is not None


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
        yield replace(finding, item=item_at((target.id,)))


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


def closed_tag(annotation: expr, *, kinds: SymbolKinds) -> bool:
    match annotation:
        case Subscript(value=value, slice=Tuple(elts=values)):
            fact = kinds.resolve(value)
            return (
                fact is not None
                and fact.module in TYPE_MODULES
                and fact.name == "Literal"
                and len(values) >= MIN_LITERAL_VALUES
            )
        case _:
            return enum_type(annotation, kinds=kinds)


def nullable(annotation: expr) -> bool:
    return (
        isinstance(annotation, BinOp)
        and isinstance(annotation.op, BitOr)
        and any(
            isinstance(side, Constant) and side.value is None
            for side in (annotation.left, annotation.right)
        )
    )


def discriminator(node: ClassDef, *, kinds: SymbolKinds) -> bool:
    fields = FrozenList(
        field for field in node.body if isinstance(field, AnnAssign)
    )
    optional = sum(nullable(field.annotation) for field in fields)
    return (
        record_shape(node)
        and optional > 0
        and any(
            closed_tag(field.annotation, kinds=kinds)
            or (
                optional >= MIN_STR_NULLABLE_FIELDS
                and isinstance(field.target, Name)
                and field.target.id in TAG_NAMES
                and (fact := kinds.resolve(field.annotation)) is not None
                and fact.module == "builtins"
                and fact.name == "str"
            )
            for field in fields
        )
    )


def named_assignments(tree: Module) -> Iterator[tuple[Name, expr]]:
    return (
        (target, value)
        for node in tree.body
        for target, value in assigned_value(node)
        if isinstance(target, Name)
    )


def module_assignments(tree: Module) -> Assignments:
    return FrozenOrderedDict(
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
    for node in walk(tree):
        match node:
            case ClassDef() if discriminator(node, kinds=kinds):
                yield guided_finding(
                    node,
                    rule=RECORD_TAGGED_UNION_DISCRIMINATOR,
                    message=DISCRIMINATOR,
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
