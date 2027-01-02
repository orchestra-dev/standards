from ast import (
    Call,
    Compare,
    Constant,
    Eq,
    Match,
    MatchAs,
    MatchMapping,
    Name,
    Return,
    match_case,
    walk,
)
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules import record_order, record_variants, std_api
from standards_python.rules.catalog import EXTERNAL_RECORD_DISPATCH
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding

MIN_VARIANTS: Final = 2
GUIDE: Final = Guided(
    note=(
        "declare the union and use `validated(payload, json.External[Output])`"
        " or `text >> decode(Json(json.External[Output]))` from std.codec."
        " Use `json.External[Output]` on a nested field. This keeps one outer key"
        " naming the record, validates only its body and rejects a second $type."
        " Check accepted inputs and error messages before changing the decoder"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({EXTERNAL_RECORD_DISPATCH: GUIDE})


def single_key(node: expr | None, *, subject: str, kinds: SymbolKinds) -> bool:
    match node:
        case Compare(left=left, ops=[Eq()], comparators=[right]):
            pass
        case _:
            return False
    match left, right:
        case (Call() as size, Constant(value=int() as count)) | (
            Constant(value=int() as count),
            Call() as size,
        ):
            pass
        case _:
            return False
    match size:
        case Call(func=measure, args=[Name(id=name)], keywords=[]):
            return (
                name == subject
                and count is not True
                and count == 1
                and qualified(kinds.resolve(measure)) == "builtins.len"
            )
        case _:
            return False


def selected(
    case: match_case,
    *,
    subject: str,
    kinds: SymbolKinds,
) -> str | None:
    match case.pattern:
        case MatchMapping(
            keys=[Constant(value=str() as label)],
            patterns=[
                MatchAs(
                    pattern=None | MatchMapping(keys=[], rest=None),
                    name=str() as body,
                )
            ],
            rest=None,
        ) if body != subject:
            pass
        case _:
            return None
    match record_variants.returned(case.body):
        case Call(func=check, args=[Name(id=value), model], keywords=[]) if (
            value == body
            and qualified(kinds.resolve(check)) == std_api.VALIDATED
        ):
            pass
        case _:
            return None
    if not single_key(case.guard, subject=subject, kinds=kinds):
        return None
    owner = kinds.resolve(model)
    if owner is None or owner.name != label:
        return None
    record = record_order.variant(owner, kinds=kinds)
    if record is None or any(
        field.startswith("Literal[") for field in record.fields.values()
    ):
        return None
    return label


def fallback(case: match_case, *, kinds: SymbolKinds) -> bool:
    match case:
        case match_case(
            pattern=MatchAs(pattern=None, name=None),
            guard=None,
            body=[Return(value=Call(func=failure, args=[_], keywords=[]))],
        ):
            return qualified(kinds.resolve(failure)) == "std.result.Err"
        case _:
            return False


def labels(node: Match, *, subject: str, kinds: SymbolKinds) -> Iterator[str]:
    match node.cases:
        case [*branches, last] if fallback(last, kinds=kinds):
            cases = FrozenList.of(branches)
        case _:
            cases = FrozenList.of(node.cases)
    if len(cases) < MIN_VARIANTS:
        return
    names = FrozenOrderedSet.of(
        selected(case, subject=subject, kinds=kinds) for case in cases
    )
    if None in names or len(names) != len(cases):
        return
    yield from (name for name in names if name is not None)


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Match(subject=Name(id=subject)) if variants := " | ".join(
                labels(node, subject=subject, kinds=kinds)
            ):
                yield guided_finding(
                    node,
                    rule=EXTERNAL_RECORD_DISPATCH,
                    message=f"one JSON key already selects the record in `{variants}`",
                    guide=GUIDE,
                )
            case _:
                pass
