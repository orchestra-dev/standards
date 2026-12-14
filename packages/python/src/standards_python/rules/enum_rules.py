from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Compare,
    Constant,
    Eq,
    FunctionDef,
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
    iter_child_nodes,
    walk,
)
from typing import Final
lazy from ast import AST, expr, pattern
lazy from collections.abc import Iterator, Mapping
lazy from pathlib import PurePath

from checks.base.exceptions import RULES, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import (
    DISPATCH_ON_A_KIND_FIELD,
    MODULE_OBJECT_SENTINEL,
    RECORD_TAGGED_UNION_DISCRIMINATOR,
)
from standards_python.rules.source import Finding, dotted, name_of

DISPATCH: Final = "Branching on a record's kind field: the record's kind decides its fields and behaviour"
DISCRIMINATOR: Final = (
    "A record with a kind tag beside `X | None` fields holds several shapes in one,"
    " and its kind decides which fields are set"
)
DISPATCH_GUIDANCE: Final = Guided(
    note=(
        "make it a union of one frozen record per kind, each with only its"
        " own fields, and `match` on the record, for example"
        " `match symbol: case Function(): ...`"
    ),
    topic=Topic.TYPES,
)
DISCRIMINATOR_GUIDANCE: Final = Guided(
    note=(
        "make it a union of one frozen record per kind, each with only its"
        " own fields, and `match` on the record. A `kind`, `type` or `tag`"
        " field annotated with `str` needs two nullable fields beside it."
        " An enum or a `Literal` of two or more values needs one."
        " A `@closed_record` class keeps the layout its wire format fixes,"
        " so convert it to and from the per-kind records at one seam"
    ),
    topic=Topic.TYPES,
)
SENTINEL_GUIDANCE: Final = Guided(
    note=(
        "use a one-member enum and compare with `is`, or use a frozen record"
        " and compare with `==`"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict({
    DISPATCH_ON_A_KIND_FIELD: DISPATCH_GUIDANCE,
    MODULE_OBJECT_SENTINEL: SENTINEL_GUIDANCE,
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

type Assignments = Mapping[tuple[int, int], expr]


def kind_field(node: expr) -> bool:
    return isinstance(node, Attribute) and (
        node.attr in TAG_NAMES or node.attr.endswith("_kind")
    )


def enum_type(node: expr, *, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(node)
    return fact is not None and fact.enum_members is not None


def enum_member(node: expr, *, kinds: SymbolKinds) -> bool:
    match node:
        case Attribute(value=base, attr=member):
            fact = kinds.resolve(base)
            return (
                fact is not None
                and fact.enum_members is not None
                and member in fact.enum_members
            )
        case _:
            return False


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
                enum_member(element, kinds=kinds) for element in elements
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
    if isinstance(node, Name):
        fact = kinds.resolve(node)
        if fact is None or fact.file != path:
            return False
        value = assignments.get((fact.line, fact.column))
        return value is not None and aggregate_members(value, kinds=kinds)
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
            return kind_field(left) and enum_member(right, kinds=kinds)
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
            return enum_member(value, kinds=kinds)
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


def module_assignments(tree: Module) -> Assignments:
    return FrozenOrderedDict(
        ((target.lineno, target.col_offset), value)
        for node in tree.body
        for target, value in assigned_value(node)
        if isinstance(target, Name)
    )


def assigned_value(node: object) -> Iterator[tuple[expr, expr]]:
    match node:
        case Assign(targets=targets, value=value):
            yield from ((target, value) for target in targets)
        case AnnAssign(target=target, value=expr() as value):
            yield target, value
        case _:
            pass


def finding(
    node: ClassDef | Compare | Match,
    *,
    rule: RuleId,
    message: str,
    guide: Guided,
) -> Finding:
    return Finding(
        line=node.lineno,
        column=node.col_offset,
        code=RULES,
        message=f"{message}; fix: {guide.note}",
        scope=rule,
        item=UNNAMED,
    )


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    path: PurePath,
) -> Iterator[Finding]:
    yield from sentinel_findings(tree, kinds=kinds)
    assignments = module_assignments(tree)
    for node in walk(tree):
        if isinstance(node, ClassDef) and discriminator(node, kinds=kinds):
            yield finding(
                node,
                rule=RECORD_TAGGED_UNION_DISCRIMINATOR,
                message=DISCRIMINATOR,
                guide=DISCRIMINATOR_GUIDANCE,
            )
        elif (
            isinstance(node, Compare)
            and compare_dispatch(
                node, kinds=kinds, assignments=assignments, path=path
            )
        ) or (isinstance(node, Match) and match_dispatch(node, kinds=kinds)):
            yield finding(
                node,
                rule=DISPATCH_ON_A_KIND_FIELD,
                message=DISPATCH,
                guide=DISPATCH_GUIDANCE,
            )


def sentinel_findings(node: AST, *, kinds: SymbolKinds) -> Iterator[Finding]:
    match node:
        case Assign(value=value) | AnnAssign(value=value):
            if (
                isinstance(value, Call)
                and not value.args
                and not value.keywords
                and (factory := kinds.resolve(value.func)) is not None
                and (factory.module, factory.name) == ("builtins", "object")
            ):
                yield Finding(
                    line=node.lineno,
                    column=node.col_offset,
                    code=RULES,
                    message=(
                        "A module sentinel made with `object()` loses its identity"
                        f" when copied between interpreters; fix: {SENTINEL_GUIDANCE.note}"
                    ),
                    scope=MODULE_OBJECT_SENTINEL,
                    item=UNNAMED,
                )
        case ClassDef() | FunctionDef() | AsyncFunctionDef():
            pass
        case _:
            for child in iter_child_nodes(node):
                yield from sentinel_findings(child, kinds=kinds)
