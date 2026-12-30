from ast import (
    Attribute,
    BinOp,
    Call,
    ClassDef,
    Constant,
    Div,
    FunctionDef,
    Name,
    Return,
    RShift,
    TypeAlias,
    expr,
    walk,
)
from typing import Final
lazy from collections.abc import Iterator
lazy from pathlib import PurePath

from librarian.core.python_bindings import Defined
from librarian.core.symbol_kinds import SymbolKinds
from std.collections import FrozenOrderedSet
lazy from librarian.core.symbol_kinds import ReadModule
lazy from std.collections import OrderedSet

from standards_python.rules.local_values import LocalValues
from standards_python.rules.record_fields import qualified

COMMAND_LOGGED: Final = "std.command.command_logged"
COMMAND_ROUTES: Final = FrozenOrderedSet((
    "std.command.checked",
    "std.command.ToFile",
    "std.command.MERGED",
    "std.command.executed",
))
FILE_STAT: Final = "std.files.file_stat"
FILE_STEPS: Final = FrozenOrderedSet((
    "std.files.file_kind",
    "std.files.file_size",
))
METADATA: Final = FILE_STEPS | FrozenOrderedSet((FILE_STAT,))
BLOCKING: Final = "std.blocking.call"
RESERVATION: Final = "std.runtime.reserved_cores"
METRICS: Final = FrozenOrderedSet((
    "std.telemetry.write_metrics",
    "std.telemetry.gauge",
    "std.telemetry.counter",
))
VALIDATED: Final = "std.codec.validated"
PIPE: Final = "std.stream.pipe"
PIPELINE: Final = "std.stream.Pipeline"
STREAMED: Final = "std.stream.streamed"
SINGLE_INPUT: Final = "std.stream._single_input"
REUSABLE_INPUT: Final = FrozenOrderedSet((
    STREAMED,
    "std.stream._require_reusable",
))
RECORD_INPUT: Final = FrozenOrderedSet((STREAMED, SINGLE_INPUT))
EXTERNAL: Final = "std.codec.json.External"
EXTERNAL_RECORDS: Final = FrozenOrderedSet((
    VALIDATED,
    EXTERNAL,
    "std.codec._model._external_schema",
))
RECORD_ORDER: Final = FrozenOrderedSet((
    VALIDATED,
    "std.codec._model._matched_record",
    "std.codec._model._matches",
))
RECORD_DEFAULTS: Final = FrozenOrderedSet((
    VALIDATED,
    "std._decode._declared_default",
    "std._decode.schema_items",
))
TOML_TEXT: Final = FrozenOrderedSet((
    "std.codec.Toml",
    "std.codec._model._prefer_text",
    "std.codec._model._temporal_union",
))
YAML: Final = "std.codec.Yaml"
PROTOBUF: Final = "std.codec.Protobuf"
DECODERS: Final = FrozenOrderedSet[str]((YAML, PROTOBUF))
SYMBOL_APIS: Final = (
    DECODERS
    | METRICS
    | TOML_TEXT
    | RECORD_DEFAULTS
    | EXTERNAL_RECORDS
    | RECORD_INPUT
    | REUSABLE_INPUT
    | RECORD_ORDER
    | METADATA
    | COMMAND_ROUTES
    | FrozenOrderedSet((RESERVATION, COMMAND_LOGGED))
)
MISSING: Final = FrozenOrderedSet[str]()


def declared(name: str, *, kinds: SymbolKinds) -> bool:
    match kinds.bound(name):
        case None:
            return False
        case fact:
            pass
    match kinds.definition(fact):
        case Defined(node=ClassDef() | FunctionDef()):
            return True
        case Defined(value=Call() | Attribute() | Name()):
            return True
        case _:
            return False


def provided(
    requested: OrderedSet[str],
    *,
    root: PurePath,
    read: ReadModule,
) -> Iterator[str]:
    return (api for api in requested if exported(api, root=root, read=read))


def exported(api: str, *, root: PurePath, read: ReadModule) -> bool:
    if api == RESERVATION:
        return shared_slots(root=root, read=read)
    module, _, name = api.rpartition(".")
    source = read(module).source
    if source is None or not source.file.is_relative_to(root):
        return False
    kinds = SymbolKinds(source, read=read)
    return supported(api, name, kinds=kinds)


def supported(api: str, name: str, *, kinds: SymbolKinds) -> bool:
    match api:
        case _ if api == SINGLE_INPUT:
            return checks_dataclass(function(name, kinds=kinds), kinds=kinds)
        case _ if api == EXTERNAL:
            return external_tag(name, kinds=kinds)
        case _ if api in FILE_STEPS:
            return path_step(name, kinds=kinds)
        case _ if api == FILE_STAT:
            operation = function(name, kinds=kinds)
            return operation is not None and configured_stat(operation)
        case _ if api == BLOCKING:
            return blocking_adapter(function(name, kinds=kinds))
        case _:
            return declared(name, kinds=kinds)


def checks_dataclass(node: FunctionDef | None, *, kinds: SymbolKinds) -> bool:
    return node is not None and any(
        isinstance(part, Call)
        and qualified(kinds.resolve(part.func)) == "dataclasses.is_dataclass"
        for part in walk(node)
    )


def external_tag(name: str, *, kinds: SymbolKinds) -> bool:
    if fact := kinds.bound(name):
        match kinds.definition(fact):
            case Defined(node=TypeAlias(type_params=[_])):
                return True
            case _:
                pass
    return False


def path_step(name: str, *, kinds: SymbolKinds) -> bool:
    if fact := kinds.bound(name):
        match kinds.definition(fact):
            case Defined(value=BinOp(op=RShift()) | Call()):
                return True
            case _:
                pass
    return False


def configured_stat(operation: FunctionDef) -> bool:
    arguments = operation.args
    return (
        not arguments.args
        and not arguments.posonlyargs
        and any(arg.arg == "follow_symlinks" for arg in arguments.kwonlyargs)
    )


def blocking_adapter(node: FunctionDef | None) -> bool:
    if node is None:
        return False
    arguments = node.args
    match arguments.kwonlyargs, arguments.kw_defaults:
        case [parameter], [expr()]:
            return (
                parameter.arg == "catching"
                and len(arguments.posonlyargs) + len(arguments.args) == 1
            )
        case _:
            return False


def function(name: str, *, kinds: SymbolKinds) -> FunctionDef | None:
    if fact := kinds.bound(name):
        match kinds.definition(fact):
            case Defined(node=FunctionDef() as node):
                return node
            case _:
                pass
    return None


def shared_path(folder: FunctionDef, *, values: LocalValues) -> bool:
    match folder.body:
        case [*_, Return(value=expr() as directory)]:
            pass
        case _:
            return False
    match values.origin(directory):
        case BinOp(
            left=BinOp(op=Div(), right=Constant(value="standards")),
            op=Div(),
            right=Constant(value="slots"),
        ):
            return any(
                isinstance(n, Constant) and n.value == "XDG_CACHE_HOME"
                for n in walk(folder)
            )
        case _:
            return False


def shared_slots(*, root: PurePath, read: ReadModule) -> bool:
    match read("std.runtime").source, read("std._cores").source:
        case runtime, cores if (
            runtime is not None
            and cores is not None
            and runtime.file.is_relative_to(root)
            and cores.file.parent == runtime.file.parent
        ):
            pass
        case _:
            return False
    api = SymbolKinds(runtime, read=read)
    reserve = function("reserved_cores", kinds=api)
    if reserve is None:
        return False
    parameters = FrozenOrderedSet(item.arg for item in reserve.args.kwonlyargs)
    allocator = SymbolKinds(cores, read=read)
    folder = function("_slot_folder", kinds=allocator)
    return (
        "at_most" in parameters
        and "wait" in parameters
        and any(
            isinstance(node, Call)
            and qualified(api.resolve(node.func)) == "std._cores.held_slots"
            for node in walk(reserve)
        )
        and folder is not None
        and shared_path(
            folder, values=LocalValues(kinds=allocator, file=cores.file)
        )
    )
