from ast import (
    AST,
    AnnAssign,
    AsyncFunctionDef,
    Attribute,
    Call,
    ClassDef,
    Compare,
    Constant,
    FunctionDef,
    In,
    Module,
    Name,
    NotIn,
    Set,
    SetComp,
    Starred,
    Store,
    Subscript,
    Tuple,
    TypeAlias,
    TypeVar,
    arguments,
    expr,
    parse,
    walk,
)
from itertools import compress
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.checked_positions import (
    checked_reads,
    singleton_unpacks,
)
from standards_python.rules.data_index import subscriptions
from standards_python.rules.source import (
    Finding,
    Rule,
    completed,
    name_of,
    parameters,
    unquoted,
)
lazy from standards_python.rules.type_applications import IndexSymbols

HASH_ORDERED_SET: Final = Rule(
    code="IMM004",
    advice="iterates in hash order, which changes per process",
)
UNORDERED_ANNOTATION: Final = Rule(
    code="IMM005",
    advice="promises no order; fix: use OrderedSet or OrderedCollection from std.collections",
)
SEQUENCE: Final = "accept `OrderedSequence[T]` for reads and use `FrozenList[T]` for frozen values"
MAPPING: Final = "accept `OrderedMapping[K, V]` for reads and use `FrozenOrderedDict[K, V]` for frozen values"
UNNAMED_COLLECTION: Final = Rule(
    code="IMM006",
    advice="has a name in std.collections",
)
SINGLETON_UNPACK: Final = (
    "one-position slice unpacked into one name; fix: use a checked position"
    " read on the frozen sequence and handle the invalid position explicitly"
)
RAW_ELEMENT_ACCESS: Final = Rule(
    code="IMM007",
    advice="raw element access; fix: use a named field, mapping lookup, iteration, or unpacking",
)
SINGLE_ITEM_TARGET: Final = Rule(
    code="IMM008",
    advice="single-item tuple target; fix: use square brackets to unpack exactly one item, as in [item] = items",
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(HASH_ORDERED_SET.code): Guided(
        note=(
            "build a set as `FrozenOrderedSet` from `std.collections`, which"
            " keeps insertion order; a set literal stays fine as the right side"
            " of `in`"
        ),
        topic=Topic.COLLECTIONS,
    ),
    RuleId(UNORDERED_ANNOTATION.code): Guided(
        note=(
            "annotate a collection as `OrderedSet` or `OrderedCollection` from"
            " `std.collections`"
        ),
        topic=Topic.TYPES,
    ),
    RuleId(UNNAMED_COLLECTION.code): Guided(
        note=f"from `std.collections`, {SEQUENCE}. For mappings, {MAPPING}",
        topic=Topic.TYPES,
    ),
    RuleId(RAW_ELEMENT_ACCESS.code): Guided(
        note=(
            "reach a value through a named field, a mapping lookup, iteration"
            " or unpacking. For a position in a frozen sequence, use local"
            " names and check `position < 0 or position >= len(items)`. Return"
            " the invalid-position error in the guard, then read"
            " `items[position]` in the next statement"
        ),
        topic=Topic.COLLECTIONS,
    ),
    RuleId(SINGLE_ITEM_TARGET.code): Guided(
        note=(
            "use `[item] = items` to unpack exactly one item. Both"
            " `(item,) = items` and `item, = items` hide the length check"
            " in a comma. Unpacking raises `ValueError` for empty or longer inputs"
        ),
        topic=Topic.COLLECTIONS,
    ),
})
UNORDERED_TYPES: Final = FrozenOrderedSet((
    "AbstractSet",
    "Collection",
    "FrozenSet",
    "Set",
    "frozenset",
    "set",
))
MAPPING_TYPES: Final = FrozenOrderedSet(("MappingProxyType", "frozendict"))
SET_CONSTRUCTORS: Final = FrozenOrderedSet(("set", "frozenset"))
SET_BUILDERS: Final = FrozenOrderedDict[type[expr], str]((
    (Set, "a set literal"),
    (SetComp, "a set comprehension"),
))


def node_annotations(node: AST) -> Iterator[expr]:
    match node:
        case FunctionDef() | AsyncFunctionDef():
            yield from filter(
                None,
                (
                    *(
                        parameter.annotation
                        for parameter in parameters(node.args)
                    ),
                    node.returns,
                ),
            )
        case _:
            pass
    match node:
        case AnnAssign() if name_of(node.target) != "__slots__":
            yield node.annotation
        case _:
            pass
    match node:
        case TypeAlias():
            yield node.value
        case _:
            pass
    match node:
        case TypeVar() if node.bound is not None:
            yield node.bound
        case _:
            pass


def every_annotation(tree: Module) -> Iterator[expr]:
    for node in walk(tree):
        yield from node_annotations(node)


def annotation_nodes(
    annotation: expr,
    *,
    anchor: expr | None = None,
) -> Iterator[tuple[expr, expr]]:
    for node in walk(annotation):
        yield from annotation_node(node, anchor=anchor)


def annotation_node(
    node: AST,
    *,
    anchor: expr | None,
) -> Iterator[tuple[expr, expr]]:
    match node:
        case Constant(value=str() as text):
            for parsed in unquoted(text):
                yield from annotation_nodes(parsed, anchor=anchor or node)
        case expr():
            yield node, anchor or node
        case _:
            pass


def is_homogeneous_tuple(node: expr) -> bool:
    match node:
        case Subscript(value=kind, slice=Tuple(elts=[_, Constant(value=last)])):
            return name_of(kind) == "tuple" and last is Ellipsis
        case _:
            return False


def membership_sets(tree: Module) -> OrderedSet[expr]:
    return FrozenOrderedSet(
        right
        for node in walk(tree)
        if isinstance(node, Compare)
        for right in compress(
            node.comparators,
            (isinstance(operator, In | NotIn) for operator in node.ops),
        )
        if isinstance(right, Set)
    )


def built_set(node: expr) -> str:
    match node:
        case Call(func=Name(id=name)) if name in SET_CONSTRUCTORS:
            return f"`{name}()`"
        case _:
            pass
    return SET_BUILDERS.get(type(node)) or ""


def hash_ordered_sets(tree: Module) -> Iterator[Finding]:
    rule = HASH_ORDERED_SET
    tested = membership_sets(tree)
    for node in walk(tree):
        match node:
            case expr() if node not in tested:
                pass
            case _:
                continue
        built = built_set(node)
        if not built:
            continue
        message = f"{built} {rule.advice}; fix: use FrozenOrderedSet"
        yield Finding(
            item=UNNAMED,
            line=node.lineno,
            column=node.col_offset,
            code=rule.code,
            message=message,
        )


def unordered_annotation(node: expr, *, place: expr) -> Finding | None:
    name = name_of(node) if isinstance(node, Name | Attribute) else None
    if name is not None and name in UNORDERED_TYPES:
        rule = UNORDERED_ANNOTATION
        message = f"`{name}` {rule.advice}"
    elif name in MAPPING_TYPES:
        rule = UNNAMED_COLLECTION
        message = f"`{name}` {rule.advice}; fix: {MAPPING}"
    elif is_homogeneous_tuple(node):
        rule = UNNAMED_COLLECTION
        message = f"`tuple[T, ...]` {rule.advice}; fix: {SEQUENCE}"
    else:
        return None
    return Finding(
        item=UNNAMED,
        line=place.lineno,
        column=place.col_offset,
        code=rule.code,
        message=message,
    )


def unordered_annotations(tree: Module) -> Iterator[Finding]:
    yield from filter(
        None,
        (
            unordered_annotation(node, place=place)
            for annotation in every_annotation(tree)
            for node, place in annotation_nodes(annotation)
        ),
    )


def is_field_lookup(node: AST, *, receiver: str) -> bool:
    match node:
        case Subscript(value=Attribute(value=Name(id=name))):
            return name == receiver
        case _:
            return False


def own_lookups(owner: ClassDef) -> Iterator[AST]:
    for method in owner.body:
        match method:
            case FunctionDef(
                name="__getitem__",
                args=arguments(args=[receiver, *_]),
            ):
                yield from (
                    node
                    for node in walk(method)
                    if is_field_lookup(node, receiver=receiver.arg)
                )
            case _:
                pass


def raw_element_accesses(
    tree: Module,
    *,
    kinds: SymbolKinds,
) -> Iterator[Finding]:
    rule = RAW_ELEMENT_ACCESS
    own = FrozenOrderedSet(
        lookup
        for owner in walk(tree)
        if isinstance(owner, ClassDef)
        for lookup in own_lookups(owner)
    )
    checked = FrozenOrderedSet(checked_reads(tree, kinds=kinds))
    annotations = FrozenList(every_annotation(tree))
    yield from (
        Finding(
            item=UNNAMED,
            line=node.lineno,
            column=node.col_offset,
            code=rule.code,
            message=rule.advice,
        )
        for node in subscriptions(
            tree,
            annotations=annotations,
            kinds=kinds,
        )
        if node not in own and node not in checked
    )
    yield from (
        Finding(
            item=UNNAMED,
            line=node.lineno,
            column=node.col_offset,
            code=rule.code,
            message=SINGLETON_UNPACK,
        )
        for node in singleton_unpacks(tree)
        if node not in own
    )


def single_item_targets(tree: Module) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Tuple(ctx=Store(), elts=[target]) if not isinstance(
                target, Starred
            ):
                yield Finding(
                    item=UNNAMED,
                    line=node.lineno,
                    column=node.col_offset,
                    code=SINGLE_ITEM_TARGET.code,
                    message=SINGLE_ITEM_TARGET.advice,
                )
            case _:
                pass


def findings(tree: Module, *, kinds: SymbolKinds) -> FrozenList[Finding]:
    return FrozenList((
        *hash_ordered_sets(tree),
        *unordered_annotations(tree),
        *raw_element_accesses(tree, kinds=kinds),
        *single_item_targets(tree),
    ))


def run(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    exceptions: Exceptions,
    index: IndexSymbols,
) -> Outcome:
    found = FrozenOrderedDict(
        (path, findings(tree, kinds=index(tree, path)))
        for path, text in sources.items()
        for tree in (parse(text, filename=path.as_posix()),)
    )
    return completed("immutability", found=found, exceptions=exceptions)
