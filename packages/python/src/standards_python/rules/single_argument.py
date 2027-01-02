from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Call,
    ClassDef,
    Constant,
    Expr,
    FunctionDef,
    Name,
    Pass,
    arg,
    arguments,
    keyword,
    walk,
)
from typing import Final
lazy from ast import Module, stmt
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.consumers import tallied
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedMapping

from standards_python.rules.catalog import POSITIONAL_SINGLE_ARGUMENT
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "pass the single argument positionally when either spelling works, "
        "as in `normalize(text)`. Keep a required keyword"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({POSITIONAL_SINGLE_ARGUMENT: GUIDE})

type Declaration = FunctionDef | AsyncFunctionDef | ClassDef


CONSTRUCTION: Final = FrozenOrderedSet("__init__", "__new__")


def ordinary(member: stmt) -> bool:
    match member:
        case (
            FunctionDef(name=other)
            | AsyncFunctionDef(name=other)
            | Assign(targets=[Name(id=other)])
            | AnnAssign(target=Name(id=other))
        ):
            return other not in CONSTRUCTION
        case Expr(value=Constant(value=str())) | Pass():
            return True
        case _:
            return False


def constructor(declaration: ClassDef) -> str | None:
    match FrozenList.of(
        member for member in declaration.body if not ordinary(member)
    ):
        case [FunctionDef(name="__init__", decorator_list=[], args=signature)]:
            match signature:
                case (
                    arguments(
                        posonlyargs=[],
                        args=[_, arg(arg=name)],
                        kwonlyargs=[],
                        vararg=None,
                        kwarg=None,
                    )
                    | arguments(
                        posonlyargs=[_],
                        args=[arg(arg=name)],
                        kwonlyargs=[],
                        vararg=None,
                        kwarg=None,
                    )
                ):
                    return name
                case _:
                    return None
        case _:
            return None


def parameter(declaration: Declaration) -> str | None:
    match declaration:
        case (
            FunctionDef(decorator_list=[], args=signature)
            | AsyncFunctionDef(decorator_list=[], args=signature)
        ):
            match signature:
                case arguments(
                    posonlyargs=[],
                    args=[arg(arg=name)],
                    kwonlyargs=[],
                    vararg=None,
                    kwarg=None,
                ):
                    return name
                case _:
                    return None
        case ClassDef(bases=[], keywords=[], decorator_list=[]):
            return constructor(declaration)
        case _:
            return None


def parameters(
    tree: Module,
    *,
    kinds: SymbolKinds,
) -> Iterator[tuple[SymbolFact, str]]:
    declarations = FrozenList.of(
        item
        for item in tree.body
        if isinstance(item, FunctionDef | AsyncFunctionDef | ClassDef)
    )
    counts = (item.name for item in declarations) ^ tallied()
    for item in declarations:
        if counts.get(item.name) != 1:
            continue
        name = parameter(item)
        if name is not None and (fact := kinds.declared(item)):
            yield fact, name


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    parameters: OrderedMapping[SymbolFact, str],
) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Call(
                func=callee, args=[], keywords=[keyword(arg=str() as name)]
            ):
                target = kinds.resolve(callee)
                if target is not None and parameters.get(target) == name:
                    yield guided_finding(
                        node,
                        rule=POSITIONAL_SINGLE_ARGUMENT,
                        message=f"`{target.name}` accepts `{name}` as its only positional argument",
                        guide=GUIDE,
                    )
            case _:
                pass
