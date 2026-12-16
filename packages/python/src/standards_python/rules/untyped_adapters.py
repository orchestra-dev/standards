from ast import (
    AST,
    Attribute,
    BinOp,
    BitOr,
    Call,
    Import,
    ImportFrom,
    Module,
    Subscript,
    Tuple,
    expr,
    unparse,
    walk,
)
from typing import Final
lazy from collections.abc import Iterator

from checks.base.exceptions import RECORD_FORMAT, Issue
from std.collections import (
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from checks.base.comments import Source

ADVICE: Final = (
    "untyped decoder; fix: supply a schema that "
    "declares the payload and its field types"
)
ANNOTATED: Final = FrozenOrderedSet((
    "typing.Annotated",
    "typing_extensions.Annotated",
))
TYPE_ADAPTERS: Final = FrozenOrderedSet((
    "pydantic.TypeAdapter",
    "pydantic.type_adapter.TypeAdapter",
))
MSGSPEC: Final = FrozenOrderedSet(
    f"msgspec.{codec}.{name}"
    for codec in ("json", "msgpack", "yaml", "toml")
    for name in ("decode", "Decoder")
)
DECODERS: Final = TYPE_ADAPTERS | MSGSPEC
BARE_TYPES: Final = FrozenOrderedSet((
    "collections.abc.Mapping",
    "collections.abc.Sequence",
    "dict",
    "frozenset",
    "list",
    "object",
    "set",
    "tuple",
    "typing.Any",
    "typing.Dict",
    "typing.FrozenSet",
    "typing.List",
    "typing.Mapping",
    "typing.Sequence",
    "typing.Set",
    "typing.Tuple",
    "typing_extensions.Any",
))


def bindings(node: AST) -> Iterator[tuple[str, str]]:
    match node:
        case Import(names=aliases):
            return (
                (alias.asname, alias.name)
                for alias in aliases
                if alias.asname is not None
            )
        case ImportFrom(module=module, names=aliases, level=0):
            return (
                (alias.asname or alias.name, f"{module}.{alias.name}")
                for alias in aliases
            )
        case _:
            return iter(())


def imported_names(tree: AST) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        pair for node in walk(tree) for pair in bindings(node)
    )


def qualified(node: expr, *, names: OrderedMapping[str, str]) -> str:
    match node:
        case Attribute(value=base, attr=attribute):
            return f"{qualified(base, names=names)}.{attribute}"
        case _:
            name = unparse(node)
            return names.get(name, name)


def untyped(node: expr, *, names: OrderedMapping[str, str]) -> bool:
    match node:
        case BinOp(left=left, op=BitOr(), right=right):
            return untyped(left, names=names) or untyped(right, names=names)
        case Subscript(value=base, slice=arguments):
            if qualified(base, names=names) in ANNOTATED:
                match arguments:
                    case Tuple(elts=elements):
                        first = next(iter(elements), None)
                        return first is None or untyped(first, names=names)
                    case _:
                        pass
            return untyped(arguments, names=names)
        case Tuple(elts=arguments):
            return any(untyped(argument, names=names) for argument in arguments)
        case _:
            return qualified(node, names=names) in BARE_TYPES


def schema_of(call: Call, *, name: str) -> expr | None:
    if name in TYPE_ADAPTERS or name.endswith(".Decoder"):
        first = next(iter(call.args), None)
        if first is not None:
            return first
    return next(
        (keyword.value for keyword in call.keywords if keyword.arg == "type"),
        None,
    )


def untyped_calls(tree: Module) -> Iterator[Call]:
    names = imported_names(tree)
    calls = (node for node in walk(tree) if isinstance(node, Call))
    for call in calls:
        name = qualified(call.func, names=names)
        if name not in DECODERS:
            continue
        schema = schema_of(call, name=name)
        if schema is None or untyped(schema, names=names):
            yield call


def issues(sources: OrderedMapping[str, Source]) -> Iterator[Issue]:
    yield from (
        Issue(
            location=f"{path}:{call.lineno}",
            message=f"[{RECORD_FORMAT}] {ADVICE}",
            rule=RECORD_FORMAT,
        )
        for path, source in sources.items()
        if isinstance(source.syntax, Module)
        and ("TypeAdapter" in source.text or "msgspec" in source.text)
        for call in untyped_calls(source.syntax)
    )
