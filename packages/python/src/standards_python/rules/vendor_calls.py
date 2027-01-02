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
    OrderedSequence,
    OrderedSet,
)
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome

from standards_python.rules.catalog import GUARDED_VENDOR_CALLS
from standards_python.rules.data_index import (
    LEXICAL_SCOPES,
    Bindings,
    reference,
    scoped_bindings,
)
from standards_python.rules.dependencies import sourced
from standards_python.rules.purity import shell_paths
from standards_python.rules.source import Finding, completed, dotted
from standards_python.rules.vendor_literals import calls, fixed_mcp_server
lazy from standards_python.rules.pyproject import Pyproject

GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(GUARDED_VENDOR_CALLS): Guided(
        note=(
            "declare the vendor exceptions a shell function handles with std's"
            " `@catching(...)` decorator"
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
    return FrozenOrderedSet.of(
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
    known: OrderedSet[str],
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
    known: OrderedSet[str],
) -> OrderedMapping[str, str]:
    return FrozenOrderedDict.of_pairs(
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


def body_protection(
    node: FunctionDef | AsyncFunctionDef,
    *,
    bindings: Bindings,
) -> CallProtection:
    decorator_name = (
        "std.effect.catching"
        if isinstance(node, AsyncFunctionDef)
        else "std.result.catching"
    )
    if any(
        isinstance(decorator, Call)
        and decorator.args
        and reference(decorator.func, bindings=bindings) == decorator_name
        for decorator in node.decorator_list
    ):
        return CallProtection.GUARDED
    return CallProtection.UNGUARDED


def unguarded_calls(
    node: AST,
    *,
    protection: CallProtection,
    bindings: Bindings,
) -> Iterator[Call]:
    match node:
        case Call() if protection is CallProtection.UNGUARDED:
            yield node
        case _:
            pass
    scoped = (
        scoped_bindings(node, outer=bindings)
        if isinstance(node, (Module, *LEXICAL_SCOPES))
        else bindings
    )
    children = (
        node.orelse
        if isinstance(node, If) and entry_point(node)
        else iter_child_nodes(node)
    )
    for child in children:
        yield from unguarded_calls(
            child,
            protection=child_protection(
                node, child=child, inherited=protection, bindings=bindings
            ),
            bindings=scoped,
        )


def child_protection(
    node: AST,
    *,
    child: AST,
    inherited: CallProtection,
    bindings: Bindings,
) -> CallProtection:
    match node:
        case FunctionDef() | AsyncFunctionDef() if child in node.body:
            return body_protection(node, bindings=bindings)
        case Lambda() if child is node.body:
            return CallProtection.UNGUARDED
        case Try() | TryStar() if node.handlers and child in node.body:
            return CallProtection.GUARDED
        case _:
            return inherited


def unguarded(call: Call, *, module: str) -> Finding:
    return Finding(
        item=UNNAMED,
        line=call.lineno,
        column=call.col_offset,
        code=GUARDED_VENDOR_CALLS,
        message=(
            f"the shell calls `{module}` without declaring its failures;"
            " fix: use std's `@catching(...)` on the function that calls it,"
            f" or, for a reviewed boundary, a `{GUARDED_VENDOR_CALLS}`"
            " exception with its reason"
        ),
    )


def file_findings(
    text: str,
    *,
    path: PurePosixPath,
    known: OrderedSet[str],
) -> Iterator[Finding]:
    tree = parse(text, filename=path.as_posix())
    names = vendor_names(tree, known=known)
    exempt = (
        FrozenOrderedSet.of(
            call
            for call, bindings in calls(tree)
            if fixed_mcp_server(call, bindings=bindings)
        )
        if "mcp" in text
        else FrozenOrderedSet()
    )
    for call in unguarded_calls(
        tree, protection=CallProtection.GUARDED, bindings=FrozenOrderedDict()
    ):
        if call not in exempt and (
            module := names.get(top_of(dotted(call.func) or ""))
        ):
            yield unguarded(call, module=module)


def check(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    known: OrderedSet[str],
) -> OrderedMapping[PurePosixPath, FrozenList[Finding]]:
    return FrozenOrderedDict.of_pairs(
        (path, FrozenList.of(file_findings(text, path=path, known=known)))
        for path, text in sources.items()
    )


def run(
    pyproject: Pyproject,
    *,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    standard: OrderedSequence[str],
) -> Outcome:
    paths = FrozenList.of(sources)
    shell = FrozenOrderedSet.of(shell_paths(pyproject, paths=paths))
    found = check(
        FrozenOrderedDict.of_pairs(
            (path, text) for path, text in sources.items() if path in shell
        ),
        known=FrozenOrderedSet(*standard, *own_packages(pyproject)),
    )
    return completed(
        GUARDED_VENDOR_CALLS,
        found=found,
        exceptions=exceptions,
    )
