from ast import (
    AsyncFunctionDef,
    ClassDef,
    FunctionDef,
    copy_location,
    parse,
    stmt,
    unparse,
)
from types import CodeType
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.values import Finding
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.consumers import tallied
from std.record import amend, record, to

from standards_python.rules.mutmut import KILLED_BY_TYPES, NUMBERED

ORIGINAL: Final = f"{NUMBERED}orig"
COMPILED_NAME: Final = "mutant"

type Function = FunctionDef | AsyncFunctionDef


@final
@record
class CompiledCode:
    co_code: bytes
    co_names: FrozenList[str]
    co_varnames: FrozenList[str]
    co_consts: FrozenList[CompiledCode | str]


type Compiled = CompiledCode | str


@final
@record
class Span:
    first: int
    last: int
    name: str


@final
@record
class Complaint:
    function: str
    rule: str
    message: str


@final
@record
class Filtered:
    killed: FrozenOrderedSet[str]
    same: FrozenOrderedSet[str]


def defined(statement: stmt) -> Iterator[stmt]:
    match statement:
        case ClassDef(body=body):
            return iter(body)
        case _:
            return iter((statement,))


def mutant_functions(source: str) -> OrderedMapping[str, Function]:
    return FrozenOrderedDict.of_pairs(
        (node.name, node)
        for statement in parse(source).body
        for node in defined(statement)
        if isinstance(node, (FunctionDef, AsyncFunctionDef))
        and NUMBERED in node.name
    )


def original_of(name: str) -> str:
    function, _, _ = name.rpartition(NUMBERED)
    return f"{function}{ORIGINAL}"


def renamed(function: Function) -> str:
    constructor = (
        AsyncFunctionDef
        if isinstance(function, AsyncFunctionDef)
        else FunctionDef
    )
    renamed = constructor(
        name=COMPILED_NAME,
        args=function.args,
        body=function.body,
        decorator_list=function.decorator_list,
        returns=function.returns,
        type_comment=function.type_comment,
        type_params=function.type_params,
    )
    return unparse(copy_location(renamed, function))


def canonical(value: object) -> Compiled:
    match value:
        case CodeType():
            return CompiledCode(
                co_code=value.co_code,
                co_names=FrozenList.of(value.co_names),
                co_varnames=FrozenList.of(value.co_varnames),
                co_consts=FrozenList.of(map(canonical, value.co_consts)),
            )
        case frozenset():
            items = sorted(map(repr, value))
            return f"frozenset:{'|'.join(items)}"
        case _:
            return f"{type(value).__qualname__}:{value!r}"


def same_bytecode(
    codes: OrderedMapping[str, Compiled],
) -> Iterator[str]:
    return (
        name
        for name, code in codes.items()
        if not name.endswith(ORIGINAL) and codes.get(original_of(name)) == code
    )


def spans_of(functions: OrderedMapping[str, Function]) -> FrozenList[Span]:
    def first_line(span: Span) -> int:
        return span.first

    return FrozenList.of(
        sorted(
            (
                Span(
                    first=node.lineno,
                    last=node.end_lineno or node.lineno,
                    name=name,
                )
                for name, node in functions.items()
            ),
            key=first_line,
        )
    )


def enclosing(line: int, *, spans: OrderedSequence[Span]) -> str | None:
    match next(
        (span for span in reversed(spans) if span.first <= line),
        None,
    ):
        case Span(last=last, name=name) if line <= last:
            return name
        case _:
            return None


def killed_by_types(
    functions: OrderedMapping[str, Function],
    *,
    findings: Iterable[Finding],
) -> OrderedSet[str]:
    spans = spans_of(functions)
    complaints = FrozenList.of(
        Complaint(
            function=name,
            rule=found.rule,
            message=found.message.replace(name, original_of(name)),
        )
        for found in findings
        if found.line is not None
        if (name := enclosing(found.line, spans=spans)) is not None
    )
    counts = complaints ^ tallied()

    def surplus(complaint: Complaint, *, count: int) -> bool:
        original = amend(
            complaint, to(Complaint, function=original_of(complaint.function))
        )
        return count > counts.get(original, 0)

    return FrozenOrderedSet.of(
        each.function
        for each, count in counts.items()
        if not each.function.endswith(ORIGINAL) and surplus(each, count=count)
    )


def filtered(
    functions: OrderedMapping[str, Function],
    *,
    codes: OrderedMapping[str, Compiled],
    findings: Iterable[Finding],
) -> Filtered:
    same = FrozenOrderedSet.of(same_bytecode(codes))
    return Filtered(
        killed=FrozenOrderedSet.of(
            name
            for name in killed_by_types(functions, findings=findings)
            if name not in same
        ),
        same=same,
    )


def function_of(key: str) -> str:
    _, _, function = key.rpartition(".")
    return function


def filtered_codes(
    codes: OrderedMapping[str, int | None],
    *,
    found: Filtered,
) -> OrderedMapping[str, int | None]:
    return FrozenOrderedDict.of_pairs(
        (key, KILLED_BY_TYPES if function in found.killed else code)
        for key, code in codes.items()
        if (function := function_of(key)) not in found.same
    )
