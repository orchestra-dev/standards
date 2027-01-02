from ast import (
    AnnAssign,
    Assign,
    Attribute,
    BinOp,
    BitAnd,
    Call,
    ClassDef,
    Compare,
    Constant,
    Expr,
    FunctionDef,
    If,
    ImportFrom,
    LShift,
    Match,
    Name,
    Return,
    RShift,
    Tuple,
    YieldFrom,
    alias,
    keyword,
    stmt,
    walk,
)
from itertools import pairwise
from typing import Final
lazy from ast import AST, Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import PROTOBUF_INPUT
from standards_python.rules.data_index import lexical_nodes, reference, suites
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding
from standards_python.rules.vendor_literals import calls, scoped
lazy from standards_python.rules.data_index import Bindings

PAYLOAD: Final = 0x7F
CONTINUATION: Final = 0x80
MESSAGE: Final = "google.protobuf.message.Message"
PROTOBUF_GUIDE: Final = Guided(
    note=(
        "when the std pin supports Protobuf, install the protobuf extra and"
        " pass the generated message class to `decode(Protobuf(Index))` from"
        " `std.codec`. For bytes already in memory, handle the Result from"
        " `Protobuf(Index).parse(data)`. Keep projection and merge policy in the caller."
        " For byte-preserving updates use `fields(data)` from `std.codec.protobuf`"
        " and copy the original slices including each tag and length"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({PROTOBUF_INPUT: PROTOBUF_GUIDE})

YAML_LOADERS: Final = FrozenOrderedSet("yaml.safe_load", "yaml.load")
YAML_GUIDE: Final = (
    "For a single schema document, install the yaml extra and use"
    " `Yaml(Schema).parse(text)` from `std.codec`. Handle the returned Result."
    " In a pipeline use `decode(Yaml(Schema))`, preceded by `decode(Utf8)` for bytes."
    " Plain on, off, yes and no stay strings. Check for duplicate keys,"
    " aliases and custom tags before switching"
)
YAML_SAFE: Final = FrozenOrderedSet("yaml.SafeLoader", "yaml.CSafeLoader")
CUSTOM: Final = FrozenOrderedSet(
    "add_constructor",
    "add_multi_constructor",
    "add_path_resolver",
    "add_implicit_resolver",
    "register_class",
)


def subset(text: expr) -> bool:
    match text:
        case Constant(value=str() as value):
            return not any(mark in value for mark in ("&", "*", "!", "---"))
        case _:
            return True


def yaml_input(node: expr, *, bindings: Bindings) -> bool:
    match node:
        case Call(func=fn, args=[text], keywords=[]):
            return (
                subset(text)
                and reference(fn, bindings=bindings) == "yaml.safe_load"
            )
        case (
            Call(func=fn, args=[text, loader], keywords=[])
            | Call(
                func=fn,
                args=[text],
                keywords=[keyword(arg="Loader", value=loader)],
            )
        ):
            return (
                subset(text)
                and reference(fn, bindings=bindings) == "yaml.load"
                and reference(loader, bindings=bindings) in YAML_SAFE
            )
        case _:
            return False


def schema_source(node: Call, *, bindings: Bindings) -> expr | None:
    match node:
        case Call(func=fn, args=[source, _], keywords=[]) if (
            reference(fn, bindings=bindings) == "std.codec.validated"
        ):
            return source
        case _:
            return None


def neighbours(tree: Module) -> Iterator[tuple[stmt, stmt]]:
    for block in walk(tree):
        for statements in suites(block):
            yield from pairwise(statements)


def prior_load(value: expr | None, *, before: stmt | None) -> Call | None:
    match value, before:
        case Call() as direct, _:
            return direct
        case Name(id=name), Assign(
            targets=[Name(id=target)], value=Call() as saved
        ) if name == target:
            return saved
        case _:
            return None


def yaml_arguments(tree: Module) -> Iterator[expr]:
    inputs = FrozenOrderedDict.of_pairs(
        (after.value, before)
        for before, after in neighbours(tree)
        if isinstance(after, (Return, Assign)) and isinstance(after.value, Call)
    )
    for call, bindings in calls(tree):
        source = schema_source(call, bindings=bindings)
        load = prior_load(source, before=inputs.get(call))
        if load and yaml_input(load, bindings=bindings):
            yield load.func


def round_trip(function: FunctionDef) -> tuple[Call, Call] | None:
    match function.body:
        case [
            Assign(
                targets=[Name(id=text)],
                value=YieldFrom(value=Call() as rendered),
            ),
            Assign(
                targets=[Name(id=result)],
                value=YieldFrom(value=Call() as parsed),
            ),
            Return(value=Name(id=returned)),
        ] if result == returned:
            pass
        case [
            Assign(
                targets=[Name(id=text)],
                value=YieldFrom(value=Call() as rendered),
            ),
            Return(value=YieldFrom(value=Call() as parsed)),
        ]:
            pass
        case _:
            return None
    match parsed:
        case Call(
            func=Attribute(value=Call() as document, attr="parse"),
            args=[Name(id=value)],
            keywords=[],
        ) if value == text:
            return rendered, document
        case _:
            return None


def json_check(function: FunctionDef, *, bindings: Bindings) -> bool:
    match round_trip(function):
        case (rendered, document):
            return (
                reference(rendered.func, bindings=bindings)
                == "std.codec.Json.render"
                and reference(document.func, bindings=bindings)
                == "std.codec.Json"
            )
        case _:
            return False


def boolean_loader(tree: Module) -> Iterator[expr]:
    bindings = scoped(tree, outer=FrozenOrderedDict())
    if not any(
        isinstance(node, ClassDef)
        and any(
            reference(base, bindings=bindings) in YAML_SAFE
            for base in node.bases
        )
        and any(
            isinstance(item, FunctionDef) and item.name == "resolve"
            for item in node.body
        )
        for node in walk(tree)
    ):
        return
    if not any(
        isinstance(node, Constant) and node.value == "tag:yaml.org,2002:bool"
        for node in walk(tree)
    ):
        return
    if any(
        isinstance(node, FunctionDef) and json_check(node, bindings=bindings)
        for node in tree.body
    ):
        yield from (
            arg
            for call, local in calls(tree)
            for arg in call.args
            if reference(arg, bindings=local) == "yaml.load"
        )


def imports(tree: Module) -> Iterator[alias]:
    for node in walk(tree):
        match node:
            case ImportFrom(module="yaml", level=0, names=names):
                yield from names
            case _:
                pass


def yaml_sites(tree: Module) -> OrderedSet[tuple[int, int]]:
    if any(
        isinstance(node, Attribute) and node.attr in CUSTOM
        for node in walk(tree)
    ):
        return FrozenOrderedSet()
    targets = FrozenList(*yaml_arguments(tree), *boolean_loader(tree))
    names = FrozenOrderedSet.of(
        node.id for node in targets if isinstance(node, Name)
    )
    imported = (
        item for item in imports(tree) if (item.asname or item.name) in names
    )
    return FrozenOrderedSet.of(
        (node.lineno, node.col_offset) for node in (*targets, *imported)
    )


def generated(node: expr, *, kinds: SymbolKinds) -> bool:
    fact = kinds.resolve(node)
    if fact is None or not fact.module.endswith("_pb2"):
        return False
    match kinds.definition(fact):
        case Defined(node=ClassDef(bases=bases)):
            return any(
                qualified(kinds.resolve_annotation(base, owner=fact)) == MESSAGE
                for base in bases
            )
        case _:
            return False


def complete_input(data: expr) -> bool:
    return isinstance(data, Name | Attribute | Constant)


def fresh_parse(
    before: stmt,
    after: stmt,
    *,
    kinds: SymbolKinds,
) -> Call | None:
    match after:
        case Expr(
            value=Call(
                func=Attribute(value=Name(id=name), attr="ParseFromString"),
                args=[data],
                keywords=[],
            ) as call
        ) if complete_input(data):
            pass
        case _:
            return None
    match before:
        case (
            Assign(
                targets=[Name(id=target)],
                value=Call(func=fn, args=[], keywords=[]),
            )
            | AnnAssign(
                target=Name(id=target),
                value=Call(func=fn, args=[], keywords=[]),
            )
        ) if target == name and generated(fn, kinds=kinds):
            return call
        case _:
            return None


def parsed_message(node: Call, *, kinds: SymbolKinds) -> bool:
    match node:
        case Call(
            func=Attribute(value=receiver, attr="FromString"),
            args=[data],
            keywords=[],
        ):
            return complete_input(data) and generated(receiver, kinds=kinds)
        case _:
            return False


def mask_for(node: BinOp) -> int | None:
    match node:
        case BinOp(op=BitAnd(), right=Constant(value=int() as value)):
            return value
        case _:
            return None


def varint(node: FunctionDef) -> bool:
    operations = FrozenList.of(
        part for part in walk(node) if isinstance(part, BinOp)
    )
    masks = FrozenOrderedSet.of(map(mask_for, operations))
    return (
        PAYLOAD in masks
        and CONTINUATION in masks
        and any(isinstance(part.op, LShift) for part in operations)
    )


def wire_bits(node: expr) -> str | None:
    match node:
        case BinOp(left=Name(id=tag), op=BitAnd(), right=Constant(value=7)):
            return tag
        case _:
            return None


def dispatch(node: stmt) -> str | None:
    match node:
        case Match(subject=Tuple(elts=[kind, *_])) | Match(subject=kind):
            return wire_bits(kind)
        case If(test=Compare(left=kind)):
            return wire_bits(kind)
        case _:
            return None


def shifted(node: AST) -> str | None:
    match node:
        case BinOp(left=Name(id=tag), op=RShift(), right=Constant(value=3)):
            return tag
        case _:
            return None


def tag_dispatch(node: FunctionDef, *, decoders: OrderedSet[str]) -> bool:
    tags = FrozenOrderedSet.of(
        tag for part in lexical_nodes(node) if (tag := shifted(part))
    )
    return (
        bool(tags)
        and any(
            dispatch(part) in tags
            for part in lexical_nodes(node)
            if isinstance(part, stmt)
        )
        and any(
            isinstance(part, Call)
            and isinstance(part.func, Name)
            and part.func.id in decoders
            for part in lexical_nodes(node)
        )
    )


def protobuf(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    calls_in_file = (node for node in walk(tree) if isinstance(node, Call))
    for node in calls_in_file:
        if parsed_message(node, kinds=kinds):
            yield guided_finding(
                node,
                rule=PROTOBUF_INPUT,
                guide=PROTOBUF_GUIDE,
                message="This decodes a complete generated protobuf message",
            )
    for before, after in neighbours(tree):
        if call := fresh_parse(before, after, kinds=kinds):
            yield guided_finding(
                call,
                rule=PROTOBUF_INPUT,
                guide=PROTOBUF_GUIDE,
                message="This parses into a fresh protobuf message",
            )
    for reader in wire_readers(tree):
        yield guided_finding(
            reader,
            rule=PROTOBUF_INPUT,
            guide=PROTOBUF_GUIDE,
            message="This wire reader splits protobuf tags and decodes variable-length integers",
        )


def wire_readers(tree: Module) -> Iterator[FunctionDef]:
    functions = FrozenList.of(
        node for node in tree.body if isinstance(node, FunctionDef)
    )
    decoders = FrozenOrderedSet.of(
        function.name for function in functions if varint(function)
    )
    return (
        reader
        for reader in functions
        if decoders and tag_dispatch(reader, decoders=decoders)
    )
