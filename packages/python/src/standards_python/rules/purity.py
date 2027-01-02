import re
from ast import (
    AST,
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    FunctionDef,
    If,
    Import,
    ImportFrom,
    Module,
    Name,
    Subscript,
    Tuple,
    TypeVar,
    arg,
    expr,
    parse,
    stmt,
    walk,
)
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Reach, Topic
from checks.base.imports import (
    ImportStatement,
    Source,
    imported,
    resolve,
    source,
)
from checks.base.items import UNNAMED
from checks.base.modules import ModuleName, module_name, within
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import stateful
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome

from standards_python.rules.catalog import PYTHON_CODE
from standards_python.rules.data_index import (
    assignments,
    imported_module,
    lexical_nodes,
    reference,
    type_parameters,
)
from standards_python.rules.pyproject import (
    TEST_SUPPORT,
    ImportContract,
    Pyproject,
)
from standards_python.rules.source import (
    Finding,
    completed,
    name_of,
    parameters,
    unquoted,
)
lazy from standards_python.rules.data_index import Bindings

PURE_MODULES: Final = FrozenOrderedSet.of(
    map(
        module_name,
        (
            "__future__",
            "abc",
            "ast",
            "base64",
            "binascii",
            "bisect",
            "builtins",
            "calendar",
            "cmath",
            "collections",
            "contextlib",
            "copy",
            "dataclasses",
            "datetime",
            "decimal",
            "defusedxml",
            "difflib",
            "enum",
            "fnmatch",
            "fractions",
            "functools",
            "graphlib",
            "hashlib",
            "heapq",
            "hmac",
            "html",
            "ipaddress",
            "itertools",
            "json",
            "keyword",
            "markdown_it",
            "math",
            "numbers",
            "operator",
            "pydantic_core",
            "re",
            "shlex",
            "statistics",
            "std.capabilities",
            "std.consumers",
            "std.effect",
            "std.result",
            "string",
            "struct",
            "textwrap",
            "tomli_w",
            "tomllib",
            "tree_sitter",
            "tree_sitter_python",
            "tree_sitter_rust",
            "tree_sitter_typescript",
            "types",
            "typing",
            "unicodedata",
            "urllib.parse",
            "uuid",
            "xml.parsers.expat",
            "zlib",
        ),
    ),
)
PURE_NAMES: Final = FrozenOrderedSet.of(
    map(
        module_name,
        (
            "io.StringIO",
            "pathlib.PurePath",
            "pathlib.PurePosixPath",
            "pathlib.PureWindowsPath",
            "tokenize.COMMENT",
            "tokenize.TokenError",
            "tokenize.generate_tokens",
        ),
    ),
)
EFFECT_TYPES: Final = FrozenOrderedSet(
    "AsyncGenerator",
    "AsyncIterable",
    "AsyncIterator",
    "Awaitable",
    "BinaryIO",
    "Callable",
    "Coroutine",
    "IO",
    "TextIO",
    "Type",
    "type",
)
VALUE_STREAMS: Final = FrozenOrderedSet("Generator", "Iterable", "Iterator")
PORT_BASES: Final = FrozenOrderedSet("ABC", "Protocol")
PYPROJECT: Final = PurePosixPath("pyproject.toml")
TOOLS: Final = FrozenList(module_name("tools"))
LAYER: Final = re.compile(r"[\w.]+")
AWAIT_IN_THE_SHELL: Final = (
    "return a `std.effect` description for the shell to run, or make it a"
    " plain `def` and await in the shell"
)
ONLY_DATA: Final = (
    "fix: take the plain values it would give, and keep it in the shell, or,"
    " if it can't apply, a `PUR003` exception with its reason"
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RuleId("PUR001"): Guided(
        note=(
            "import in a core module only core modules, the pure standard"
            " library modules and what `[tool.standards] pure` lists; import"
            " the rest in the shell and pass its results into the core"
        ),
        topic=Topic.IMPORTS,
        reach=Reach.CORE,
    ),
    RuleId("PUR002"): Guided(
        note=(
            "list in `[tool.standards] pure` only a module that a core module"
            " imports and no layer contract or built-in pure module covers"
        ),
        topic=Topic.LAYERS,
    ),
    RuleId("PUR003"): Guided(
        note=(
            "take plain values or synchronous streams of values in public core"
            " functions, and keep streams out of fields. A plain `def` that"
            " returns `std.effect.Effect` can take a port declared as the"
            " payload of a std service or capability. Bind that port in the"
            " shell, along with files, clients and callbacks"
        ),
        topic=Topic.FUNCTIONS,
        reach=Reach.CORE,
    ),
})


def layer_contracts(pyproject: Pyproject) -> Iterator[ImportContract]:
    return (
        contract
        for contract in pyproject.tools.import_linter.contracts
        if contract.kind == "layers"
    )


def contract_cores(contract: ImportContract) -> Iterator[ModuleName]:
    lowest = next(reversed(contract.layer_settings.layers), "")
    layers = FrozenList.of(found.group() for found in LAYER.finditer(lowest))
    return (
        container.child(module_name(layer))
        for container in contract.containers
        for layer in layers
    )


def core_modules(pyproject: Pyproject) -> OrderedSequence[ModuleName]:
    return FrozenList.of(
        core
        for contract in layer_contracts(pyproject)
        for core in contract_cores(contract)
    )


def trusted_modules(pyproject: Pyproject) -> FrozenList[ModuleName]:
    return FrozenList(*core_modules(pyproject), *pyproject.tools.pure)


def product_paths(
    pyproject: Pyproject,
    *,
    paths: Iterable[PurePosixPath],
) -> Iterator[PurePosixPath]:
    if pyproject.name == TEST_SUPPORT:
        return iter(())
    return (path for path in paths if PYTHON_CODE.side(path) == "sources")


def shell_paths(
    pyproject: Pyproject,
    *,
    paths: Iterable[PurePosixPath],
) -> Iterator[PurePosixPath]:
    cores = core_modules(pyproject)
    containers = FrozenList.of(
        container
        for contract in layer_contracts(pyproject)
        for container in contract.containers
    )
    return (
        path
        for path in product_paths(pyproject, paths=paths)
        if within(source(path).module, roots=containers)
        and in_shell(path, cores=cores)
    )


def effect_paths(
    pyproject: Pyproject,
    *,
    paths: Iterable[PurePosixPath],
) -> OrderedSequence[PurePosixPath]:
    sources = FrozenList.of(paths)
    shell = FrozenOrderedSet.of(shell_paths(pyproject, paths=sources))
    return FrozenList.of(
        path
        for path in sources
        if path in shell
        or (
            within(source(path).module, roots=TOOLS)
            and PYTHON_CODE.side(path) == "sources"
        )
    )


def in_shell(
    path: PurePosixPath,
    *,
    cores: OrderedSequence[ModuleName],
) -> bool:
    return bool(cores) and not within(source(path).module, roots=cores)


def type_checking(test: expr) -> bool:
    return (isinstance(test, Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, Attribute) and test.attr == "TYPE_CHECKING"
    )


def guarded_imports(block: If) -> OrderedSet[tuple[int, int]]:
    return FrozenOrderedSet.of(
        (node.lineno, node.col_offset)
        for statement in block.body
        for node in walk(statement)
        if isinstance(node, Import | ImportFrom)
    )


def typing_only(tree: Module) -> OrderedSet[tuple[int, int]]:
    return FrozenOrderedSet.of(
        position
        for block in walk(tree)
        if isinstance(block, If) and type_checking(block.test)
        for position in guarded_imports(block)
    )


def pure_members(
    members: OrderedSequence[ModuleName],
    *,
    pure: OrderedSequence[ModuleName],
) -> bool:
    return bool(members) and all(
        member in PURE_NAMES or within(member, roots=pure) for member in members
    )


def pure_import(
    name: ModuleName,
    *,
    members: OrderedSequence[ModuleName],
    pure: OrderedSequence[ModuleName],
) -> bool:
    return within(name, roots=pure) or pure_members(members, pure=pure)


def annotation_expression(node: AST) -> expr | None:
    match node:
        case arg(annotation=annotation) | AnnAssign(annotation=annotation):
            return annotation
        case FunctionDef(returns=returns) | AsyncFunctionDef(returns=returns):
            return returns
        case _:
            return None


def annotation_references(annotation: expr) -> Iterator[Name]:
    match annotation:
        case Name():
            yield annotation
        case BinOp(left=left, op=BitOr(), right=right):
            yield from annotation_references(left)
            yield from annotation_references(right)
        case Subscript(value=outer, slice=inner):
            yield from annotation_references(outer)
            yield from annotation_references(inner)
        case Tuple(elts=elements):
            for element in elements:
                yield from annotation_references(element)
        case _:
            return


def path_used_as_type(tree: Module, statement: stmt) -> bool:
    match statement:
        case ImportFrom(
            module="pathlib", level=0, is_lazy=1, names=[member]
        ) if statement in tree.body and member.name == "Path":
            binding = member.asname or member.name
        case _:
            return False
    references = FrozenOrderedSet.of(
        node
        for node in walk(tree)
        if isinstance(node, Name) and node.id == binding
    )
    annotations = FrozenOrderedSet.of(
        reference
        for node in walk(tree)
        if (annotation := annotation_expression(node)) is not None
        for reference in annotation_references(annotation)
    )
    return bool(references) and all(
        reference in annotations for reference in references
    )


def allowed_import(
    found: ImportStatement,
    *,
    tree: Module,
    pure: OrderedSequence[ModuleName],
) -> bool:
    return pure_import(
        found.module, members=found.members, pure=pure
    ) or path_used_as_type(tree, found.statement)


def import_findings(
    tree: Module,
    *,
    origin: Source,
    pure: OrderedSequence[ModuleName],
) -> Iterator[Finding]:
    typed = typing_only(tree)
    yield from (
        Finding(
            item=UNNAMED,
            line=found.statement.lineno,
            column=found.statement.col_offset,
            code="PUR001",
            message=(
                f"the core imports `{found.module}`; fix: import it in the"
                " shell and pass its results into the core, or, if"
                f" `{found.module}` is pure, a `PUR001:{found.module}`"
                " exception with its reason"
            ),
            scope=found.module,
        )
        for found in imported(tree, origin=origin)
        if (found.statement.lineno, found.statement.col_offset) not in typed
        and not allowed_import(found, tree=tree, pure=pure)
    )


def coverage(
    entry: ModuleName,
    *,
    cores: OrderedSequence[ModuleName],
    trusted: OrderedSequence[ModuleName],
) -> str | None:
    covers = (
        ("the `PURE_MODULES` entry", FrozenList.of(PURE_MODULES)),
        ("the project's core", cores),
        ("the dependency core", trusted),
    )
    return next(
        (
            f"{label} `{root}`"
            for label, roots in covers
            for root in roots
            if within(entry, roots=(root,))
        ),
        None,
    )


def imported_by(
    entry: ModuleName,
    *,
    trees: OrderedMapping[PurePosixPath, Module],
) -> bool:
    return any(
        pure_import(found.module, members=found.members, pure=FrozenList(entry))
        for path, tree in trees.items()
        for found in imported(tree, origin=source(path))
    )


def declared_finding(entry: ModuleName, *, reason: str) -> Finding:
    return Finding(
        item=UNNAMED,
        line=1,
        column=0,
        code="PUR002",
        message=(
            f"`{entry}` in `[tool.standards] pure` {reason}; fix: remove it"
            " from the list"
        ),
    )


def declared_findings(
    declared: OrderedSequence[ModuleName],
    *,
    trees: OrderedMapping[PurePosixPath, Module],
    cores: OrderedSequence[ModuleName],
    trusted: OrderedSequence[ModuleName],
) -> Iterator[Finding]:
    for entry in declared:
        if covered := coverage(entry, cores=cores, trusted=trusted):
            yield declared_finding(
                entry,
                reason=f"is pure already: {covered} covers it",
            )
        elif not imported_by(entry, trees=trees):
            yield declared_finding(
                entry,
                reason="is stale: no core module imports it",
            )


def callback(node: ClassDef) -> bool:
    members = FrozenList.of(
        member.name for member in node.body if isinstance(member, FunctionDef)
    )
    return members == ("__call__",)


def port(node: ClassDef) -> bool:
    return not callback(node) and (
        any(
            isinstance(base, Name | Attribute) and name_of(base) in PORT_BASES
            for base in node.bases
        )
        or any(
            keyword.arg == "metaclass"
            and isinstance(keyword.value, Name | Attribute)
            and name_of(keyword.value) == "ABCMeta"
            for keyword in node.keywords
        )
    )


def ports(tree: Module) -> OrderedSet[str]:
    return FrozenOrderedSet.of(
        node.name
        for node in walk(tree)
        if isinstance(node, ClassDef) and port(node)
    )


STD_EFFECT: Final = "std.effect.Effect"
STD_SERVICE: Final = "std.effect.Service"
STD_CAPABILITY: Final = "std.capabilities.capability"
NO_BINDINGS: Final = FrozenOrderedDict[str, str]()


def type_bindings(node: AST, *, origin: Source) -> Iterator[tuple[str, str]]:
    match node:
        case Import():
            yield from map(imported_module, node.names)
        case ImportFrom():
            module = resolve(node, origin=origin)
            yield from (
                (alias.asname or alias.name, f"{module}.{alias.name}")
                for alias in node.names
            )
        case ClassDef(name=name):
            yield name, f"{origin.module}.{name}"
        case _:
            yield from (
                (name, "")
                for name, _ in assignments(node, bindings=NO_BINDINGS)
            )


def module_bindings(tree: Module, *, origin: Source) -> Bindings:
    return FrozenOrderedDict.of_pairs(
        binding
        for node in lexical_nodes(tree)
        for binding in type_bindings(node, origin=origin)
    )


def provided_port(node: stmt, *, bindings: Bindings) -> Iterator[str]:
    match node:
        case ClassDef(bases=bases):
            yield from (
                reference(base.slice, bindings=bindings)
                for base in bases
                if isinstance(base, Subscript)
                and reference(base.value, bindings=bindings) == STD_SERVICE
            )
        case Assign(value=Call() as call) | AnnAssign(value=Call() as call) if (
            reference(call.func, bindings=bindings) == STD_CAPABILITY
        ):
            match call.args:
                case [shape] | [_, shape]:
                    yield reference(shape, bindings=bindings)
                case _:
                    pass
        case _:
            pass


def module_ports(tree: Module, *, bindings: Bindings) -> Iterator[str]:
    for node in tree.body:
        yield from provided_port(node, bindings=bindings)


@final
@stateful
class CorePorts:
    names: OrderedSet[str]
    qualified: OrderedSet[str]
    provided: OrderedSet[str]


def core_ports(
    trees: OrderedMapping[PurePosixPath, Module],
    *,
    bindings: OrderedMapping[PurePosixPath, Bindings],
) -> CorePorts:
    return CorePorts(
        names=FrozenOrderedSet.of(
            name for tree in trees.values() for name in ports(tree)
        ),
        qualified=FrozenOrderedSet.of(
            f"{source(path).module}.{node.name}"
            for path, tree in trees.items()
            for node in tree.body
            if isinstance(node, ClassDef) and port(node)
        ),
        provided=FrozenOrderedSet.of(
            value
            for path, tree in trees.items()
            for value in module_ports(
                tree, bindings=bindings.get(path, NO_BINDINGS)
            )
            if value
        ),
    )


def annotated(annotation: expr | None) -> expr | None:
    match annotation:
        case Constant(value=str() as text):
            return next(unquoted(text), None)
        case _:
            return annotation


def returns_effect(annotation: expr | None, *, bindings: Bindings) -> bool:
    looked = annotated(annotation)
    base = looked.value if isinstance(looked, Subscript) else looked
    return reference(base, bindings=bindings) == STD_EFFECT


def resolved_ports(
    annotation: expr | None,
    *,
    bindings: Bindings,
    qualified: OrderedSet[str],
) -> Iterator[str]:
    if annotation is None:
        return
    for node in walk(annotation):
        match node:
            case Constant(value=str() as text):
                for parsed in unquoted(text):
                    yield from resolved_ports(
                        parsed, bindings=bindings, qualified=qualified
                    )
            case Name() | Attribute() if (
                reference(node, bindings=bindings) in qualified
            ):
                if name := name_of(node):
                    yield name
            case _:
                pass


class ApiScope(Enum):
    MODULE = auto()
    NESTED = auto()


def blocked_inputs(
    given: ApiInput,
    *,
    ports: CorePorts,
    bindings: Bindings,
    scope: ApiScope,
) -> Iterator[str]:
    function = isinstance(given.node, FunctionDef)
    fixed = EFFECT_TYPES if function else EFFECT_TYPES | VALUE_STREAMS
    typed = FrozenOrderedDict.of(bindings) | FrozenOrderedDict.of_pairs(
        type_parameters(given.node)
    )
    approved = (
        step_inputs(given.node, bindings=typed, ports=ports)
        if scope is ApiScope.MODULE
        else FrozenOrderedSet[str]()
    )
    for annotation in given.annotations:
        yield from (name for name in names(annotation) if name in fixed)
        if annotation in approved:
            continue
        yield from (name for name in names(annotation) if name in ports.names)
        yield from resolved_ports(
            annotation, bindings=typed, qualified=ports.qualified
        )


def step_inputs(
    node: stmt,
    *,
    bindings: Bindings,
    ports: CorePorts,
) -> OrderedSet[expr]:
    match node:
        case FunctionDef() if returns_effect(node.returns, bindings=bindings):
            provided = ports.provided & ports.qualified
            return FrozenOrderedSet.of(
                annotation
                for annotation in parameter_annotations(node)
                if annotation is not None
                and reference(annotated(annotation), bindings=bindings)
                in provided
            )
        case _:
            return FrozenOrderedSet()


def names(annotation: expr | None) -> Iterator[str]:
    if annotation is None:
        return
    for node in walk(annotation):
        yield from node_names(node)


def node_names(node: AST) -> Iterator[str]:
    match node:
        case Constant(value=str() as text):
            for parsed in unquoted(text):
                yield from names(parsed)
        case Name():
            yield node.id
        case Attribute():
            yield node.attr
        case _:
            pass


def is_public(name: str) -> bool:
    return not name.startswith("_") or (
        name.startswith("__") and name.endswith("__")
    )


def parameter_annotations(node: FunctionDef) -> Iterator[expr | None]:
    yield from (argument.annotation for argument in parameters(node.args))


def bounds(node: FunctionDef | ClassDef) -> Iterator[expr | None]:
    for parameter in node.type_params:
        match parameter:
            case TypeVar():
                yield parameter.bound
            case _:
                pass


@final
@stateful
class ApiInput:
    name: str
    node: stmt
    annotations: FrozenList[expr | None]


def api_inputs(
    body: Iterable[stmt],
    *,
    owner: ClassDef | None = None,
) -> Iterator[ApiInput]:
    for node in body:
        yield from api_input(node, owner=owner)


def api_input(node: stmt, *, owner: ClassDef | None) -> Iterator[ApiInput]:
    match node:
        case FunctionDef() if is_public(node.name):
            yield ApiInput(
                name=node.name,
                node=node,
                annotations=FrozenList(
                    *parameter_annotations(node), *bounds(node)
                ),
            )
        case ClassDef() if is_public(node.name):
            yield ApiInput(
                name=node.name,
                node=node,
                annotations=FrozenList.of(bounds(node)),
            )
            yield from api_inputs(node.body, owner=node)
        case AnnAssign(target=Name(id=name)) if owner is not None and is_public(
            name
        ):
            yield ApiInput(
                name=name,
                node=node,
                annotations=FrozenList(node.annotation),
            )
        case _:
            pass


def api_findings(
    tree: Module,
    *,
    ports: CorePorts,
    bindings: Bindings,
) -> Iterator[Finding]:
    for given in api_inputs(tree.body):
        taken = FrozenOrderedSet.of(
            blocked_inputs(
                given,
                ports=ports,
                bindings=bindings,
                scope=ApiScope.MODULE
                if given.node in tree.body
                else ApiScope.NESTED,
            )
        )
        yield from (
            Finding(
                item=UNNAMED,
                line=given.node.lineno,
                column=given.node.col_offset,
                code="PUR003",
                message=f"`{given.name}` takes `{found}`; {ONLY_DATA}",
            )
            for found in taken
        )
    yield from (
        Finding(
            item=UNNAMED,
            line=node.lineno,
            column=node.col_offset,
            code="PUR003",
            message=f"`{node.name}` is async; fix: {AWAIT_IN_THE_SHELL}",
        )
        for node in walk(tree)
        if isinstance(node, AsyncFunctionDef)
    )


NO_MODULES: Final = FrozenList[ModuleName]()


def check(
    trees: OrderedMapping[PurePosixPath, Module],
    *,
    cores: OrderedSequence[ModuleName],
    trusted: OrderedSequence[ModuleName] = NO_MODULES,
    declared: OrderedSequence[ModuleName] = NO_MODULES,
) -> FrozenOrderedDict[PurePosixPath, FrozenList[Finding]]:
    pure = FrozenList(*PURE_MODULES, *declared, *cores, *trusted)
    bindings = FrozenOrderedDict.of_pairs(
        (path, module_bindings(tree, origin=source(path)))
        for path, tree in trees.items()
    )
    declared_ports = core_ports(trees, bindings=bindings)
    listed = FrozenList.of(
        declared_findings(declared, trees=trees, cores=cores, trusted=trusted),
    )
    return FrozenOrderedDict(
        *(
            (
                path,
                FrozenList(
                    *import_findings(tree, origin=source(path), pure=pure),
                    *api_findings(
                        tree,
                        ports=declared_ports,
                        bindings=bindings.get(path, NO_BINDINGS),
                    ),
                ),
            )
            for path, tree in trees.items()
        ),
        *(((PYPROJECT, listed),) if listed else ()),
    )


def in_core(path: PurePosixPath, *, cores: OrderedSequence[ModuleName]) -> bool:
    return within(source(path).module, roots=cores)


def core_paths(
    pyproject: Pyproject,
    *,
    paths: Iterable[PurePosixPath],
) -> Iterator[PurePosixPath]:
    cores = core_modules(pyproject)
    return (
        path
        for path in product_paths(pyproject, paths=paths)
        if in_core(path, cores=cores)
    )


def run(
    pyproject: Pyproject,
    *,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    trusted: OrderedSequence[ModuleName] = NO_MODULES,
) -> Outcome:
    cores = core_modules(pyproject)
    core = FrozenOrderedSet.of(core_paths(pyproject, paths=sources))
    trees = FrozenOrderedDict.of_pairs(
        (path, parse(text, filename=path.as_posix()))
        for path, text in sources.items()
        if path in core
    )
    return completed(
        "purity",
        found=check(
            trees,
            cores=cores,
            trusted=trusted,
            declared=pyproject.tools.pure,
        ),
        exceptions=exceptions,
    )
