import ast
from bisect import bisect_right
from copy import replace
from types import CodeType
from typing import Final, final
lazy from collections.abc import Iterator, Mapping, Sequence

from checks.base.values import Finding
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from standards_python.rules.mutmut import KILLED_BY_TYPES, NUMBERED

ORIGINAL: Final = f"{NUMBERED}orig"
COMPILED_NAME: Final = "mutant"

type Function = ast.FunctionDef | ast.AsyncFunctionDef


@final
@record
class CompiledCode:
    code: bytes
    names: FrozenList[str]
    variables: FrozenList[str]
    constants: FrozenList[CompiledCode | str]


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


def defined(statement: ast.stmt) -> Iterator[ast.stmt]:
    match statement:
        case ast.ClassDef(body=body):
            return iter(body)
        case _:
            return iter((statement,))


def mutant_functions(source: str) -> FrozenOrderedDict[str, Function]:
    return FrozenOrderedDict(
        (node.name, node)
        for statement in ast.parse(source).body
        for node in defined(statement)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and NUMBERED in node.name
    )


def original_of(name: str) -> str:
    function, _, _ = name.rpartition(NUMBERED)
    return f"{function}{ORIGINAL}"


def renamed(function: Function) -> str:
    return ast.unparse(replace(function, name=COMPILED_NAME))


def canonical(value: object) -> Compiled:
    match value:
        case CodeType():
            return CompiledCode(
                code=value.co_code,
                names=FrozenList(value.co_names),
                variables=FrozenList(value.co_varnames),
                constants=FrozenList(map(canonical, value.co_consts)),
            )
        case frozenset():
            return f"frozenset:{'|'.join(sorted(map(repr, value)))}"
        case _:
            return f"{type(value).__qualname__}:{value!r}"


def same_bytecode(codes: Mapping[str, Compiled]) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        name
        for name, code in codes.items()
        if not name.endswith(ORIGINAL) and codes.get(original_of(name)) == code
    )


def spans_of(functions: Mapping[str, Function]) -> FrozenList[Span]:
    return FrozenList(
        sorted(
            (
                Span(
                    first=node.lineno,
                    last=node.end_lineno or node.lineno,
                    name=name,
                )
                for name, node in functions.items()
            ),
            key=lambda span: span.first,
        )
    )


def enclosing(line: int, *, spans: Sequence[Span]) -> str | None:
    index = bisect_right(spans, line, key=lambda span: span.first)
    match spans[index - 1] if index else None:
        case Span(last=last, name=name) if line <= last:
            return name
        case _:
            return None


def killed_by_types(
    functions: Mapping[str, Function],
    *,
    findings: Sequence[Finding],
) -> FrozenOrderedSet[str]:
    spans = spans_of(functions)
    complaints = FrozenList(
        Complaint(
            function=name,
            rule=found.rule,
            message=found.message.replace(name, original_of(name)),
        )
        for found in findings
        if found.line is not None
        if (name := enclosing(found.line, spans=spans)) is not None
    )
    return FrozenOrderedSet(
        each.function
        for each in complaints
        if not each.function.endswith(ORIGINAL)
        and complaints.count(each)
        > complaints.count(replace(each, function=original_of(each.function)))
    )


def filtered(
    functions: Mapping[str, Function],
    *,
    codes: Mapping[str, Compiled],
    findings: Sequence[Finding],
) -> Filtered:
    same = same_bytecode(codes)
    return Filtered(
        killed=FrozenOrderedSet(
            name
            for name in killed_by_types(functions, findings=findings)
            if name not in same
        ),
        same=same,
    )


def filtered_codes(
    codes: Mapping[str, int | None],
    *,
    found: Filtered,
) -> FrozenOrderedDict[str, int | None]:
    return FrozenOrderedDict(
        (key, KILLED_BY_TYPES if function in found.killed else code)
        for key, code in codes.items()
        if (function := key.rpartition(".")[2]) not in found.same
    )
