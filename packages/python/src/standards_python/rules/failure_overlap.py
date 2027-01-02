from ast import (
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BitOr,
    Call,
    Constant,
    FunctionDef,
    Name,
    Subscript,
    Tuple,
    unparse,
    walk,
)
from pathlib import PurePosixPath
from typing import Final, final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.ast_grep import Position, item_at_position
from checks.base.exceptions import RULES
from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.consumers import grouped
from std.record import record
from std.result import Ok
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.items import FindingItem
lazy from checks.base.values import Outcome
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_python.rules.catalog import FAILURE_OVERLAP
from standards_python.rules.items import module_items
from standards_python.rules.source import Finding, completed, unquoted
lazy from standards_python.rules.type_applications import IndexSymbols

GUIDE: Final = Guided(
    note=(
        "give `@failing` or `@effect(failing=...)` a concrete success type "
        "that cannot contain the failure class"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({FAILURE_OVERLAP: GUIDE})


@final
@record
class Candidate:
    path: PurePosixPath
    line: int
    column: int
    after: int
    indent: str
    item: FindingItem
    decorator: str
    failure: str
    member: str
    parameters: str


def failure_argument(call: Call) -> expr | None:
    match call:
        case Call(args=[Name() | Attribute() as failure], keywords=[]):
            return failure
        case Call(args=[], keywords=[keyword]) if (
            keyword.arg == "failing"
            and isinstance(keyword.value, Name | Attribute)
        ):
            return keyword.value
        case _:
            return None


def decorator_name(call: Call, *, kinds: SymbolKinds) -> str:
    fact = kinds.resolve(call.func)
    if fact is None:
        return ""
    match fact.module, fact.name, bool(call.args):
        case "std.result", "failing", True:
            return "@failing"
        case "std.effect", "effect", False:
            return "@effect"
        case _:
            return ""


def members(
    annotation: expr,
    *,
    owner: SymbolFact,
    kinds: SymbolKinds,
) -> Iterator[expr]:
    match annotation:
        case Constant(value=str() as quoted):
            for parsed in unquoted(quoted):
                yield from members(parsed, owner=owner, kinds=kinds)
        case Constant(value=None):
            pass
        case BinOp(left=left, op=BitOr(), right=right):
            yield from members(left, owner=owner, kinds=kinds)
            yield from members(right, owner=owner, kinds=kinds)
        case Subscript(value=base, slice=parameters) if (
            (fact := kinds.resolve_annotation(base, owner=owner)) is not None
            and fact.module == "typing"
            and fact.name in {"Union", "Optional"}
        ):
            parts = (
                parameters.elts
                if isinstance(parameters, Tuple)
                else (parameters,)
            )
            for part in parts:
                yield from members(part, owner=owner, kinds=kinds)
        case _:
            yield annotation


def has_failure_decorator(function: FunctionDef | AsyncFunctionDef) -> bool:
    return function.returns is not None and any(
        isinstance(decorator, Call) and failure_argument(decorator) is not None
        for decorator in function.decorator_list
    )


def decorated(tree: Module) -> Iterator[FunctionDef | AsyncFunctionDef]:
    return (
        node
        for node in walk(tree)
        if isinstance(node, FunctionDef | AsyncFunctionDef)
        and has_failure_decorator(node)
    )


def type_parameters(function: FunctionDef | AsyncFunctionDef) -> str:
    if not function.type_params:
        return ""
    return f"[{', '.join(map(unparse, function.type_params))}]"


def failure_decorators(
    function: FunctionDef | AsyncFunctionDef,
    *,
    kinds: SymbolKinds,
) -> Iterator[tuple[str, str]]:
    for call in function.decorator_list:
        match call:
            case Call() if (argument := failure_argument(call)) and (
                spelling := decorator_name(call, kinds=kinds)
            ):
                yield spelling, unparse(argument)
            case _:
                pass


def function_candidates(
    function: FunctionDef | AsyncFunctionDef,
    *,
    path: PurePosixPath,
    tree: Module,
    kinds: SymbolKinds,
    lines: OrderedMapping[int, str],
) -> Iterator[Candidate]:
    annotation = function.returns
    if annotation is None:
        return
    if not (owner := kinds.declared(function)):
        return
    position = Position(line=annotation.lineno, column=annotation.col_offset)
    item = item_at_position(
        path,
        start=position,
        items=module_items(path, tree=tree),
    )
    types = FrozenOrderedSet.of(
        unparse(member)
        for member in members(annotation, owner=owner, kinds=kinds)
    )
    for spelling, failure in failure_decorators(function, kinds=kinds):
        yield from (
            Candidate(
                path=path,
                line=position.line,
                column=position.column,
                after=function.end_lineno or function.lineno,
                indent=lines.get(function.lineno, "")[: function.col_offset],
                item=item,
                decorator=spelling,
                failure=failure,
                member=member,
                parameters=type_parameters(function),
            )
            for member in types
            if member != failure
        )


def file_candidates(
    path: PurePosixPath,
    *,
    text: str,
    index: IndexSymbols,
) -> Iterator[Candidate]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            pass
        case _:
            return
    if not (functions := FrozenList.of(decorated(tree))):
        return
    kinds = index(tree, path)
    source_lines = text.splitlines()
    lines = FrozenOrderedDict.of_pairs(enumerate(source_lines, start=1))
    for function in functions:
        yield from function_candidates(
            function, path=path, tree=tree, kinds=kinds, lines=lines
        )


def candidates(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    index: IndexSymbols,
) -> Iterator[Candidate]:
    return (
        hit
        for path, text in sources.items()
        for hit in file_candidates(path, text=text, index=index)
    )


def finding(candidate: Candidate) -> Finding:
    return Finding(
        line=candidate.line,
        column=candidate.column,
        code=RULES,
        scope=FAILURE_OVERLAP,
        item=candidate.item,
        message=(
            f"Return member `{candidate.member}` overlaps failure class "
            f"`{candidate.failure}` in `{candidate.decorator}`"
            f"; fix: {GUIDE.note}"
        ),
    )


def candidate_path(candidate: Candidate) -> PurePosixPath:
    return candidate.path


def outcome(
    candidates: OrderedSequence[Candidate],
    *,
    paths: OrderedSequence[PurePosixPath],
    exceptions: Exceptions,
) -> Outcome:
    groups = candidates ^ grouped(by=candidate_path)
    return completed(
        FAILURE_OVERLAP,
        found=FrozenOrderedDict.of_pairs(
            (
                path,
                FrozenList.of(
                    finding(candidate) for candidate in groups.get(path, ())
                ),
            )
            for path in paths
        ),
        exceptions=exceptions,
    )
