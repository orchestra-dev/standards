from ast import AST, Attribute, Call, Module, Name
from enum import Enum, auto
from functools import partial
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from checks.base import imports
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.imports import imported, parsed_module
from checks.base.stale import reported
from checks.base.values import Finding, Outcome
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Ok
lazy from checks.base.imports import ImportStatement
lazy from checks.base.modules import ModuleName
lazy from std.collections import OrderedMapping, OrderedSet

from standards_python.rules import source
from standards_python.rules.direct_io import (
    APIS,
    BUILTINS,
    COMMAND_APIS,
    Scope,
    resolved,
    scan,
)
from standards_python.rules.pyproject import shell_containers
lazy from standards_python.rules.pyproject import Pyproject

SHELL_IO: Final = RuleId("shell-layer-io")
SHARED_STORES: Final = RuleId("shared-stores")
MIN_STORES: Final = 2
PROCESS: Final = FrozenOrderedSet(
    "builtins.print",
    "builtins.input",
    "os.environ",
    "os.environb",
    "os.getenv",
    "os.getenvb",
    "sys.argv",
    "sys.stdin",
    "sys.stdout",
    "sys.stderr",
)
PROGRAMS: Final = FrozenOrderedSet("shutil.which", "sys.executable")
PROCESS_READS: Final = PROCESS - FrozenOrderedSet(
    "builtins.print", "builtins.input", "os.getenv", "os.getenvb"
)
PATH_CONTEXT: Final = FrozenOrderedSet(
    "pathlib.Path.absolute",
    "pathlib.Path.cwd",
    "pathlib.Path.expanduser",
    "pathlib.Path.home",
)
EXTERNAL_IO: Final = APIS | PROGRAMS | PROCESS | PATH_CONTEXT
GUIDANCE: Final = Guided(
    note="keep process inputs in the interface and move other I/O to a store",
    topic=Topic.FUNCTIONS,
)


def inside(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(f"{prefix}.")


def owner(api: str) -> str:
    if api in PROCESS:
        return "interface"
    if api.startswith("sqlite3."):
        return "database store"
    if (
        api in COMMAND_APIS
        or api in PROGRAMS
        or api.startswith(("os.exec", "os.spawn"))
    ):
        return "process store"
    if api.startswith("socket."):
        return "network store"
    return "file store"


def access(node: AST, *, scope: Scope) -> str:
    match node:
        case Call(func=callee):
            return resolved(callee, bindings=scope.bindings)
        case (Attribute() | Name()) as read:
            name = resolved(read, bindings=scope.bindings)
            return (
                name
                if name in PROCESS_READS
                or name == "sys.executable"
                or name in PATH_CONTEXT
                else ""
            )
        case _:
            return ""


class IoLayer(Enum):
    INTERFACE = auto()
    APPLICATION = auto()


def io(node: AST, scope: Scope, *, layer: IoLayer) -> Iterator[source.Finding]:
    api = access(node, scope=scope)
    if api in PROCESS and layer is IoLayer.INTERFACE:
        return
    match node:
        case Call() | Attribute() | Name() if api in EXTERNAL_IO:
            yield source.guided_finding(
                node,
                rule=SHELL_IO,
                message=f"`{api}` belongs in the {owner(api)}",
                guide=GUIDANCE,
            )
        case _:
            pass


def io_findings(
    sources: OrderedMapping[PurePosixPath, Module],
    *,
    shell: str,
) -> Iterator[Finding]:
    for path, tree in sources.items():
        module = imports.source(path).module
        interface = inside(str(module), f"{shell}.interfaces")
        if not interface and not inside(str(module), f"{shell}.application"):
            continue
        yield from FrozenOrderedSet.of(
            Finding(
                rule=SHELL_IO,
                message=found.message,
                path=path,
                line=found.line,
            )
            for found in scan(
                tree,
                scope=Scope(
                    bindings=BUILTINS,
                    names=module.parts,
                    judge=partial(
                        io,
                        layer=IoLayer.INTERFACE
                        if interface
                        else IoLayer.APPLICATION,
                    ),
                ),
            )
        )


def store(module: str, *, infrastructure: str) -> str | None:
    if not module.startswith(f"{infrastructure}."):
        return None
    name, _, _ = module.removeprefix(f"{infrastructure}.").partition(".")
    return name if name != "shared" else None


def destinations(
    statement: ImportStatement,
    *,
    modules: OrderedSet[ModuleName],
) -> Iterator[ModuleName]:
    if members := FrozenList.of(
        member for member in statement.members if member in modules
    ):
        yield from members
    elif statement.module in modules:
        yield statement.module


def store_imports(
    sources: OrderedMapping[PurePosixPath, Module],
    *,
    infrastructure: str,
) -> Iterator[tuple[str, ModuleName]]:
    modules = FrozenOrderedSet.of(
        imports.source(path).module for path in sources
    )
    for path, tree in sources.items():
        origin = imports.source(path)
        if name := store(str(origin.module), infrastructure=infrastructure):
            for statement in imported(tree, origin=origin):
                yield from (
                    (name, target)
                    for target in destinations(statement, modules=modules)
                )


def shared_message(stores: OrderedSet[str]) -> str:
    fix = (
        f"move it into the {next(iter(stores))} store"
        if stores
        else "remove it or move it to the store that needs it"
    )
    return f"shared infrastructure needs at least two stores; fix: {fix}"


def shared_findings(
    sources: OrderedMapping[PurePosixPath, Module],
    *,
    infrastructure: str,
) -> Iterator[Finding]:
    shared = f"{infrastructure}.shared"
    dependencies = FrozenOrderedSet.of(
        store_imports(sources, infrastructure=infrastructure)
    )
    for path, tree in sources.items():
        module = imports.source(path).module
        if not inside(str(module), shared) or (
            str(module) == shared and not tree.body
        ):
            continue
        stores = FrozenOrderedSet.of(
            name for name, target in dependencies if target == module
        )
        if len(stores) >= MIN_STORES:
            continue
        yield Finding(
            rule=SHARED_STORES,
            path=path,
            message=shared_message(stores),
        )


def container_findings(
    shell: str,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[Finding]:
    def shell_module(path: PurePosixPath, *, text: str) -> Module | None:
        name = str(imports.source(path).module)
        if not inside(name, shell):
            return None
        match parsed_module(text, filename=path.as_posix()):
            case Ok(tree):
                return tree
            case _:
                return None

    trees = FrozenOrderedDict.of_pairs(
        (path, tree)
        for path, text in sources.items()
        if (tree := shell_module(path, text=text)) is not None
    )
    yield from io_findings(trees, shell=shell)
    yield from shared_findings(trees, infrastructure=f"{shell}.infrastructure")


def inspect_shell(
    project: Pyproject,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Outcome:
    return reported(
        finding
        for container in shell_containers(project.tools.import_linter)
        for finding in container_findings(f"{container}.shell", sources=sources)
    )
