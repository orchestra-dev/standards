from ast import (
    AST,
    AsyncFor,
    AsyncFunctionDef,
    BoolOp,
    Break,
    Call,
    ClassDef,
    Constant,
    Continue,
    ExceptHandler,
    Expr,
    For,
    FunctionDef,
    If,
    IfExp,
    Import,
    ImportFrom,
    Name,
    Return,
    Try,
    TryStar,
    While,
    expr,
    iter_child_nodes,
    parse,
    stmt,
)
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import STR001, STR002, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.imports import Source, resolve, source
from checks.base.items import UNNAMED, ItemName
from checks.base.modules import module_name
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import amend, stateful, to
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome

from standards_python.rules.data_index import imported_module
from standards_python.rules.source import (
    Finding,
    Rule,
    completed,
    dotted,
    parameters,
)

type Function = FunctionDef | AsyncFunctionDef

RECEIVERS: Final = FrozenOrderedSet("self", "cls")


TRIVIAL_WRAPPER: Final = Rule(
    code=STR001,
    advice="adds no behaviour; inline it",
)
COGNITIVE_COMPLEXITY: Final = Rule(code=STR002, advice="flatten it")
COGNITIVE_LIMIT: Final = 10
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId(STR001): Guided(
        note=(
            "call the target directly in place of a function that only passes"
            " its arguments on to another call"
        ),
        topic=Topic.FUNCTIONS,
    ),
    RuleId(STR002): Guided(
        note=(
            f"keep each function's cognitive complexity at {COGNITIVE_LIMIT} or"
            " under: return early, match on the shape, and move a nested branch"
            " into a named function"
        ),
        topic=Topic.CONTROL_FLOW,
    ),
})


@final
@stateful
class Definition:
    name: str
    node: Function | ClassDef
    owner: ClassDef | None


@final
@stateful
class Module:
    name: str
    imports: FrozenOrderedDict[str, str]
    definitions: FrozenList[Definition]


def modules_imported(statement: Import) -> Iterator[tuple[str, str]]:
    yield from (imported_module(alias) for alias in statement.names)


def names_imported(
    statement: ImportFrom,
    *,
    origin: Source,
) -> Iterator[tuple[str, str]]:
    resolved = resolve(statement, origin=origin)
    for alias in statement.names:
        imported_name = resolved.child(module_name(alias.name))
        name = str(imported_name)
        yield alias.asname or alias.name, name


def imported(statement: stmt, *, origin: Source) -> Iterator[tuple[str, str]]:
    match statement:
        case Import():
            yield from modules_imported(statement)
        case ImportFrom():
            yield from names_imported(statement, origin=origin)
        case _:
            pass


def bindings(
    body: Iterable[stmt],
    *,
    origin: Source,
) -> Iterator[tuple[str, str | None]]:
    for statement in body:
        match statement:
            case ClassDef() | FunctionDef() | AsyncFunctionDef():
                yield statement.name, None
            case _:
                yield from imported(statement, origin=origin)


def imports_bound(
    body: Iterable[stmt],
    *,
    origin: Source,
) -> Iterator[tuple[str, str]]:
    last = FrozenOrderedDict.of_pairs(bindings(body, origin=origin))
    return ((name, bound) for name, bound in last.items() if bound is not None)


def definitions(
    body: Iterable[stmt],
    *,
    prefix: str,
    owner: ClassDef | None,
) -> Iterator[Definition]:
    for statement in body:
        match statement:
            case ClassDef():
                name = f"{prefix}.{statement.name}"
                yield Definition(name=name, node=statement, owner=None)
                yield from definitions(
                    statement.body,
                    prefix=name,
                    owner=statement,
                )
            case FunctionDef() | AsyncFunctionDef():
                name = f"{prefix}.{statement.name}"
                yield Definition(name=name, node=statement, owner=owner)
                yield from definitions(statement.body, prefix=name, owner=None)
            case _:
                pass


def parsed(path: PurePosixPath, *, text: str) -> Module:
    tree = parse(text, filename=path.as_posix())
    origin = source(path)
    imports = FrozenOrderedDict.of_pairs(
        imports_bound(tree.body, origin=origin)
    )
    name = str(origin.module)
    return Module(
        name=name,
        imports=imports,
        definitions=FrozenList.of(
            definitions(tree.body, prefix=name, owner=None)
        ),
    )


def candidates(name: str, *, module: Module) -> Iterator[str]:
    root, _, rest = name.partition(".")
    origin = module.imports.get(root)
    if origin is not None:
        yield f"{origin}.{rest}" if rest else origin
    else:
        yield name
        if not rest:
            yield f"{module.name}.{name}"


def returned(function: Function) -> expr | None:
    statements = FrozenList.of(
        statement
        for statement in function.body
        if not (
            isinstance(statement, Expr)
            and isinstance(statement.value, Constant)
            and isinstance(statement.value.value, str)
        )
    )
    only = next(iter(statements)) if len(statements) == 1 else None
    return only.value if isinstance(only, Return) else None


def forwarded(
    definition: Definition,
    *,
    function: Function,
) -> OrderedSequence[str]:
    return FrozenList.of(
        parameter.arg
        for parameter in parameters(function.args)
        if not (definition.owner and parameter.arg in RECEIVERS)
    )


def calls_through(
    value: Call,
    *,
    definition: Definition,
    module: Module,
    symbols: OrderedSet[str],
) -> bool:
    name = dotted(value.func)
    target = (
        next((c for c in candidates(name, module=module) if c in symbols), None)
        if name is not None
        else None
    )
    return target is not None and target != definition.name


def kept(definition: Definition, *, function: Function) -> bool:
    name = function.name
    owner = definition.owner
    return (
        bool(function.decorator_list)
        or (name.startswith("__") and name.endswith("__"))
        or bool(owner and (owner.bases or owner.keywords))
    )


def passes_exactly(call: Call, *, names: OrderedSequence[str]) -> bool:
    arguments = FrozenList.of(
        argument.id for argument in call.args if isinstance(argument, Name)
    )
    return (
        bool(names)
        and not call.keywords
        and len(arguments) == len(call.args)
        and sorted(arguments) == sorted(names)
    )


def trivial_wrapper(
    definition: Definition,
    *,
    function: Function,
    module: Module,
    symbols: OrderedSet[str],
) -> Finding | None:
    value = returned(function)
    names = forwarded(definition, function=function)
    wraps = (isinstance(value, Name) and value.id in names) or (
        isinstance(value, Call)
        and passes_exactly(value, names=names)
        and calls_through(
            value,
            definition=definition,
            module=module,
            symbols=symbols,
        )
    )
    if kept(definition, function=function) or not wraps:
        return None
    rule = TRIVIAL_WRAPPER
    message = f"`{function.name}` {rule.advice}"
    return Finding(
        item=UNNAMED,
        line=function.lineno,
        column=function.col_offset,
        code=rule.code,
        message=message,
    )


def scored(nodes: Iterable[AST], *, nesting: int) -> int:
    return sum(cognitive(node, nesting=nesting) for node in nodes)


def clause(body: Iterable[stmt], *, nesting: int) -> int:
    found = FrozenList.of(body)
    return 1 + nesting + scored(found, nesting=nesting + 1) if found else 0


def alternatives(branch: If, *, nesting: int) -> int:
    match branch.orelse:
        case (If(col_offset=column) as chained,) if column == branch.col_offset:
            heads = (chained.test, *chained.body)
            return (
                1
                + nesting
                + scored(heads, nesting=nesting + 1)
                + alternatives(chained, nesting=nesting)
            )
        case body:
            return clause(body, nesting=nesting)


def flow_break(node: AST, *, nesting: int) -> int | None:
    match node:
        case If(test=test, body=body):
            heads = (test, *body)
            tail = alternatives(node, nesting=nesting + 1)
        case (
            For(target=target, iter=iterable, body=body, orelse=orelse)
            | AsyncFor(target=target, iter=iterable, body=body, orelse=orelse)
        ):
            heads = (target, iterable, *body)
            tail = clause(orelse, nesting=nesting + 1)
        case While(test=test, body=body, orelse=orelse):
            heads = (test, *body)
            tail = clause(orelse, nesting=nesting + 1)
        case ExceptHandler() | IfExp():
            heads = FrozenList.of(iter_child_nodes(node))
            tail = 0
        case _:
            return None
    return 1 + nesting + scored(heads, nesting=nesting + 1) + tail


def cognitive(node: AST, *, nesting: int) -> int:
    match node:
        case BoolOp(values=values):
            return len(values) - 1 + scored(values, nesting=nesting)
        case Break() | Continue():
            return 1
        case (
            Try(body=body, handlers=handlers, orelse=orelse, finalbody=end)
            | TryStar(
                body=body,
                handlers=handlers,
                orelse=orelse,
                finalbody=end,
            )
        ):
            return scored((*body, *handlers, *end), nesting=nesting) + clause(
                orelse,
                nesting=nesting,
            )
        case _:
            score = flow_break(node, nesting=nesting)
            return (
                score
                if score is not None
                else scored(iter_child_nodes(node), nesting=nesting)
            )


def cognitive_complexity(function: Function) -> Finding | None:
    returns = filter(None, (function.returns,))
    parts = (function.args, *function.body, *returns, *function.type_params)
    score = scored(parts, nesting=0)
    if score <= COGNITIVE_LIMIT:
        return None
    rule = COGNITIVE_COMPLEXITY
    message = (
        f"`{function.name}` has cognitive complexity {score},"
        f" above {COGNITIVE_LIMIT}; {rule.advice}"
    )
    return Finding(
        item=UNNAMED,
        line=function.lineno,
        column=function.col_offset,
        code=rule.code,
        message=message,
    )


def function_findings(
    definition: Definition,
    *,
    module: Module,
    symbols: OrderedSet[str],
) -> Iterator[Finding]:
    function = definition.node
    match function:
        case ClassDef():
            return
        case _:
            pass
    name = definition.name.removeprefix(f"{module.name}.")
    qualifier = ItemName(segments=FrozenList.of(name.split(".")))
    found = filter(
        None,
        (
            trivial_wrapper(
                definition,
                function=function,
                module=module,
                symbols=symbols,
            ),
            cognitive_complexity(function),
        ),
    )
    yield from (
        amend(finding, to(Finding, scope=qualifier)) for finding in found
    )


def findings(module: Module, *, symbols: OrderedSet[str]) -> Iterator[Finding]:
    return (
        finding
        for definition in module.definitions
        for finding in function_findings(
            definition,
            module=module,
            symbols=symbols,
        )
    )


def run(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    exceptions: Exceptions,
) -> Outcome:
    modules = FrozenOrderedDict.of_pairs(
        (path, parsed(path, text=text)) for path, text in sources.items()
    )
    symbols = FrozenOrderedSet.of(
        definition.name
        for module in modules.values()
        for definition in module.definitions
    )
    found = FrozenOrderedDict.of_pairs(
        (path, FrozenList.of(findings(module, symbols=symbols)))
        for path, module in modules.items()
    )
    return completed("structure", found=found, exceptions=exceptions)
