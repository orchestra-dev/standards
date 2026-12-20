from ast import (
    AnnAssign,
    Assign,
    Attribute,
    Call,
    ClassDef,
    Constant,
    FunctionDef,
    Module,
    Name,
    walk,
)
from itertools import chain
from typing import Final
lazy from ast import stmt
lazy from collections.abc import Iterator
lazy from pathlib import PurePosixPath

from checks.base.imports import parsed_module
from std.collections import FrozenList, FrozenOrderedSet
from std.result import Ok
lazy from checks.base.ast_grep import Match
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_python.rules import hook_bases, runtime_folds
from standards_python.rules.vendor_literals import source_position

type Point = tuple[int, int]
type Site = tuple[str, Point]
SLOTTED_BASE: Final = "FURB180"
CLASS_CONFIG: Final = "B010"
LINT: Final = FrozenOrderedSet((SLOTTED_BASE, CLASS_CONFIG))
CALLBACK: Final = "keyword-only-tail"
NAMESPACE: Final = "namespaces-are-declared"
REFLECTION: Final = "no-reflection"
SCOPED: Final = FrozenOrderedSet((CALLBACK, NAMESPACE, REFLECTION))
SCHEDULING: Final = "structured-tasks"


def declares_slots(member: stmt) -> bool:
    match member:
        case (
            AnnAssign(target=Name(id="__slots__"))
            | Assign(targets=[Name(id="__slots__")])
        ):
            return True
        case _:
            return False


def lint_sites(tree: Module) -> Iterator[Site]:
    for node in walk(tree):
        match node:
            case ClassDef() if any(map(declares_slots, node.body)):
                yield from (
                    (SLOTTED_BASE, (item.lineno, item.col_offset))
                    for item in node.keywords
                    if item.arg == "metaclass"
                )
            case Call(
                func=Name(id="setattr"),
                args=[_, Constant(value="__pydantic_config__"), _],
            ):
                yield CLASS_CONFIG, (node.lineno, node.col_offset)
            case _:
                pass


def schema_hooks(tree: Module) -> Iterator[str]:
    members = (node.body for node in tree.body if isinstance(node, ClassDef))
    for member in chain.from_iterable(members):
        match member:
            case Assign(
                targets=[Name(id="__get_pydantic_core_schema__")],
                value=Name(id=hook),
            ):
                yield hook
            case _:
                pass


def callback_sites(tree: Module) -> Iterator[Site]:
    hooks = FrozenOrderedSet(schema_hooks(tree))
    for node in tree.body:
        match node:
            case FunctionDef(name=name, args=args) if name in hooks:
                match (*args.posonlyargs, *args.args):
                    case [_, _, handler]:
                        yield CALLBACK, (handler.lineno, handler.col_offset)
                    case _:
                        pass
            case _:
                pass


def protocol_sites(tree: Module) -> Iterator[Site]:
    yield from callback_sites(tree)
    for node in walk(tree):
        match node:
            case Attribute(attr="__dict__"):
                yield NAMESPACE, (node.lineno, node.col_offset)
            case Call(func=Attribute(attr="__new__") as constructor):
                yield REFLECTION, (constructor.lineno, constructor.col_offset)
            case _:
                pass


def locations(text: str) -> Iterator[Site]:
    match parsed_module(text):
        case Ok(tree):
            pass
        case _:
            return iter(())
    lines = FrozenList(text.encode().splitlines())
    return (
        (rule, source_position(line, offset, lines=lines))
        for rule, (line, offset) in protocol_sites(tree)
    )


def reported(
    matched: OrderedSequence[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[Match]:
    paths = FrozenOrderedSet(
        match.path for match in matched if match.rule in SCOPED
    )
    allowed = FrozenOrderedSet(
        (path, rule, point)
        for path, text in sources.items()
        if path in paths
        for rule, point in locations(text)
    )
    hooks = hook_bases.runtime_findings(matched, sources=sources)
    return (
        match
        for match in runtime_folds.reported(hooks, sources=sources)
        if match.rule != SCHEDULING
        and (match.path, match.rule, (match.line, match.column)) not in allowed
    )
