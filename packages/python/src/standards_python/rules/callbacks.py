from ast import (
    Call,
    FunctionDef,
    Name,
    NamedExpr,
    Return,
    Starred,
    Yield,
    YieldFrom,
    arg,
    arguments,
)
from functools import partial
from typing import Final, final
lazy from ast import AST, Module, expr
lazy from collections.abc import Iterator
lazy from pathlib import PurePosixPath

from checks.base.exceptions import RULES, RuleId
from checks.base.imports import parsed_module, source
from checks.base.items import item_at
from librarian.core.python_bindings import (
    FoundModule,
    MissingModule,
    ModuleName,
    ModuleSearch,
    ModuleSource,
)
from librarian.core.symbol_kinds import SymbolKinds
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.result import Ok
lazy from librarian.core.python_bindings import ModuleLookup, SymbolFact
lazy from std.collections import OrderedMapping

from standards_python.rules.data_index import (
    lexical_nodes,
    reference,
    scoped_bindings,
)
from standards_python.rules.direct_io import (
    APIS,
    ASYNC_COMMANDS,
    BUILTINS,
    Execution,
    Scope,
    advice,
    resolved,
    scan,
)
from standards_python.rules.source import Finding, describe
lazy from standards_python.rules.data_index import Bindings

IMMEDIATE_IO_CALLBACK: Final = RuleId("immediate-io-callback")
LAZY_IO: Final = FrozenOrderedSet(
    *ASYNC_COMMANDS,
    "os.walk",
    "pathlib.Path.glob",
    "pathlib.Path.rglob",
    "pathlib.Path.walk",
)


@final
@record
class Callback:
    name: str
    keyword: str | None


def caught_callback(node: expr, *, bindings: Bindings) -> expr | None:
    match node:
        case Call(
            func=Call(
                func=Call(func=factory),
                args=[callback],
                keywords=[],
            )
        ) if reference(factory, bindings=bindings) == "std.result.catching":
            return callback
        case _:
            return None


def invoked(node: Call, *, bindings: Bindings) -> expr | None:
    match node:
        case Call(func=callee, args=[argument], keywords=[]) if (
            reference(callee, bindings=bindings) == "std.result.raised"
        ):
            return caught_callback(argument, bindings=bindings)
        case Call(func=Name() as callee):
            return callee
        case _:
            return None


def first_parameter(node: FunctionDef) -> Callback | None:
    match node.args:
        case arguments(posonlyargs=[arg(arg=name), *_]):
            return Callback(name=name, keyword=None)
        case arguments(args=[arg(arg=name), *_]):
            return Callback(name=name, keyword=name)
        case _:
            return None


def forwarded(node: FunctionDef, *, outer: Bindings) -> Callback | None:
    match node.body:
        case [Return(value=Call() as returned)] if not node.decorator_list:
            pass
        case _:
            return None
    if any(
        isinstance(child, Yield | YieldFrom | NamedExpr)
        for child in lexical_nodes(returned)
    ):
        return None
    if (callback := first_parameter(node)) is None:
        return None
    bindings = scoped_bindings(node, outer=outer)
    match invoked(returned, bindings=bindings):
        case Name(id=name) if name == callback.name:
            return callback
        case _:
            return None


def forwarders(
    module: Module,
    *,
    kinds: SymbolKinds,
) -> Iterator[tuple[SymbolFact, Callback]]:
    outer = scoped_bindings(module, outer=BUILTINS)
    for node in module.body:
        match node:
            case FunctionDef() if (
                callback := forwarded(node, outer=outer)
            ) is not None and (fact := kinds.declared(node)) is not None:
                yield fact, callback
            case _:
                pass


def argument(call: Call, *, callback: Callback) -> expr | None:
    match call.args:
        case [Starred(), *_]:
            return None
        case [first, *_]:
            if callback.keyword is not None and any(
                option.arg == callback.keyword for option in call.keywords
            ):
                return None
            return first
        case _:
            return next(
                (
                    option.value
                    for option in call.keywords
                    if callback.keyword is not None
                    and option.arg == callback.keyword
                ),
                None,
            )


def judge(
    node: AST,
    scope: Scope,
    *,
    kinds: SymbolKinds,
    targets: OrderedMapping[SymbolFact, Callback],
) -> Iterator[Finding]:
    match node:
        case Call() if Execution.ASYNC not in scope.execution:
            pass
        case _:
            return
    if (fact := kinds.resolve(node.func)) is None or (
        callback := targets.get(fact)
    ) is None:
        return
    if (value := argument(node, callback=callback)) is None:
        return
    api = resolved(value, bindings=scope.bindings)
    if api in APIS and api not in LAZY_IO:
        yield diagnostic(node, scope=scope, api=api, forwarder=fact)


def diagnostic(
    node: Call,
    *,
    scope: Scope,
    api: str,
    forwarder: SymbolFact,
) -> Finding:
    location = f"{forwarder.file}:{forwarder.line}:{forwarder.column + 1}"
    note = advice(api)
    return Finding(
        line=node.lineno,
        column=node.col_offset,
        code=RULES,
        scope=IMMEDIATE_IO_CALLBACK,
        item=item_at(scope.names),
        message=(
            f"`{api}` runs synchronously through `{forwarder.name}` at {location}. "
            f"{note[:1].upper()}{note[1:]}."
        ),
    )


def parsed(path: PurePosixPath, *, text: str) -> ModuleSource | None:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            return ModuleSource(
                module=ModuleName(str(source(path).module)),
                file=path,
                tree=tree,
            )
        case _:
            return None


def evaluate(sources: OrderedMapping[PurePosixPath, str]) -> FrozenList[str]:
    modules: FrozenOrderedDict[str, ModuleSource] = FrozenOrderedDict.of_pairs(
        (module.module, module)
        for path, text in sorted(sources.items())
        if (module := parsed(path, text=text)) is not None
    )

    def read(name: str) -> ModuleLookup:
        if (found := modules.get(name)) is None:
            return MissingModule(search=ModuleSearch())
        return FoundModule(
            source=found,
            search=ModuleSearch(candidates=FrozenList(found.file)),
        )

    indexes = FrozenList.of(
        (
            PurePosixPath(module.file),
            module,
            SymbolKinds(module, read=read),
        )
        for module in modules.values()
    )
    targets = FrozenOrderedDict.of_pairs(
        entry
        for _, module, kinds in indexes
        for entry in forwarders(module.tree, kinds=kinds)
    )
    return (
        FrozenList.of(
            describe(path, finding=finding)
            for path, module, kinds in indexes
            for finding in scan(
                module.tree,
                scope=Scope(
                    bindings=BUILTINS,
                    names=source(path).module.parts,
                    judge=partial(judge, kinds=kinds, targets=targets),
                ),
            )
        )
        if targets
        else FrozenList()
    )
