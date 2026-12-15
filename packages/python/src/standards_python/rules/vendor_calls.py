from ast import (
    AST,
    AsyncFunctionDef,
    Call,
    Compare,
    Constant,
    Eq,
    FunctionDef,
    If,
    Import,
    ImportFrom,
    Lambda,
    Module,
    Name,
    Try,
    TryStar,
    iter_child_nodes,
    parse,
    walk,
)
from enum import Enum, auto
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome
lazy from std.collections import Membership

from standards_python.rules.catalog import GUARDED_VENDOR_CALLS
from standards_python.rules.dependencies import sourced
from standards_python.rules.purity import shell_paths
from standards_python.rules.source import Finding, completed, dotted
lazy from standards_python.rules.pyproject import Pyproject

type Function = FunctionDef | AsyncFunctionDef | Lambda

GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(GUARDED_VENDOR_CALLS): Guided(
        note=(
            "call a vendor library in the shell inside a `try` whose handler"
            " returns `Err(...)` from `std.result` or raises the project's own"
            " error"
        ),
        topic=Topic.ERRORS,
    ),
})


def top_of(module: str) -> str:
    top, _, _ = module.partition(".")
    return top


def own_packages(pyproject: Pyproject) -> OrderedSet[str]:
    linter = pyproject.tools.import_linter
    roots = (linter.root_package,) if linter.root_package is not None else ()
    return FrozenOrderedSet(
        top
        for top in (
            *(
                module.top()
                for module in (
                    *roots,
                    *linter.root_packages,
                    *(
                        container
                        for contract in linter.contracts
                        for container in contract.containers
                    ),
                )
            ),
            *(
                top_of(entry.name.replace("-", "_"))
                for entry in sourced(pyproject)
            ),
        )
        if top
    )


def bound_modules(
    node: AST,
    *,
    known: Membership[str],
) -> Iterator[tuple[str, str]]:
    match node:
        case Import(names=names):
            yield from (
                (alias.asname or top_of(alias.name), alias.name)
                for alias in names
                if top_of(alias.name) not in known
            )
        case ImportFrom(module=str() as module, level=0, names=names) if (
            top_of(module) not in known
        ):
            yield from ((alias.asname or alias.name, module) for alias in names)
        case _:
            pass


def vendor_names(
    tree: Module,
    *,
    known: Membership[str],
) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        bound
        for node in walk(tree)
        for bound in bound_modules(node, known=known)
    )


def entry_point(node: If) -> bool:
    match node.test:
        case Compare(
            left=Name(id="__name__"),
            ops=[Eq()],
            comparators=[Constant(value="__main__")],
        ):
            return True
        case _:
            return False


class CallProtection(Enum):
    GUARDED = auto()
    UNGUARDED = auto()


def calls_within(
    nodes: Iterable[AST], *, protection: CallProtection
) -> Iterator[Call]:
    for node in nodes:
        yield from unguarded_calls(node, protection=protection)


def tried_calls(
    node: Try | TryStar, *, protection: CallProtection
) -> Iterator[Call]:
    yield from calls_within(
        node.body,
        protection=CallProtection.GUARDED if node.handlers else protection,
    )
    yield from calls_within(
        (*node.handlers, *node.orelse, *node.finalbody),
        protection=protection,
    )


def deferred_calls(
    node: Function, *, protection: CallProtection
) -> Iterator[Call]:
    later = node.body if isinstance(node.body, list) else (node.body,)
    for child in iter_child_nodes(node):
        deferred = any(child is statement for statement in later)
        yield from unguarded_calls(
            child,
            protection=CallProtection.UNGUARDED if deferred else protection,
        )


def unguarded_calls(node: AST, *, protection: CallProtection) -> Iterator[Call]:
    match node:
        case Try() | TryStar():
            yield from tried_calls(node, protection=protection)
        case FunctionDef() | AsyncFunctionDef() | Lambda():
            yield from deferred_calls(node, protection=protection)
        case If() if entry_point(node):
            yield from calls_within(node.orelse, protection=protection)
        case _:
            if (
                isinstance(node, Call)
                and protection is CallProtection.UNGUARDED
            ):
                yield node
            yield from calls_within(
                FrozenList(iter_child_nodes(node)),
                protection=protection,
            )


def unguarded(call: Call, *, module: str) -> Finding:
    return Finding(
        item=UNNAMED,
        line=call.lineno,
        column=call.col_offset,
        code=GUARDED_VENDOR_CALLS,
        message=(
            f"the shell calls `{module}` outside a `try` whose handler returns"
            " or raises, so the vendor's own exception escapes; fix: call it"
            " in a `try` whose handler returns `Err(...)` from"
            " `std.result` or raises the project's own error,"
            f" or, for a reviewed boundary, a `{GUARDED_VENDOR_CALLS}`"
            " exception with its reason"
        ),
    )


def file_findings(
    text: str,
    *,
    path: str,
    known: Membership[str],
) -> Iterator[Finding]:
    tree = parse(text, filename=path)
    names = vendor_names(tree, known=known)
    for call in unguarded_calls(tree, protection=CallProtection.GUARDED):
        if module := names.get(top_of(dotted(call.func) or "")):
            yield unguarded(call, module=module)


def check(
    sources: OrderedMapping[str, str],
    *,
    known: Membership[str],
) -> OrderedMapping[str, FrozenList[Finding]]:
    return FrozenOrderedDict(
        (path, FrozenList(file_findings(text, path=path, known=known)))
        for path, text in sources.items()
    )


def run(
    pyproject: Pyproject,
    *,
    sources: OrderedMapping[str, str],
    exceptions: Exceptions,
    standard: OrderedSequence[str],
) -> Outcome:
    shell = FrozenOrderedSet(shell_paths(pyproject, paths=FrozenList(sources)))
    return completed(
        GUARDED_VENDOR_CALLS,
        found=check(
            FrozenOrderedDict(
                (path, text) for path, text in sources.items() if path in shell
            ),
            known=FrozenOrderedSet((*standard, *own_packages(pyproject))),
        ),
        exceptions=exceptions,
    )
