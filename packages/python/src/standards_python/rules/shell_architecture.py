from ast import AST, Attribute, Call, Module, Name
from enum import Enum, auto
from functools import partial
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from checks.base import imports
from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.imports import imported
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
    Scope,
    resolved,
    scan,
)
from standards_python.rules.items import parsed_module
from standards_python.rules.purity import layer_contracts
from standards_python.rules.pyproject import LayerCoverage
lazy from standards_python.rules.pyproject import Pyproject

SHELL_IO: Final = RuleId("shell-layer-io")
SHARED_STORES: Final = RuleId("shared-stores")
MIN_STORES: Final = 2
LAYERS: Final = FrozenList(("(__main__)", "shell", "core"))
PROCESS: Final = FrozenOrderedSet((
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
))
PROGRAMS: Final = FrozenOrderedSet(("shutil.which", "sys.executable"))
PROCESS_READS: Final = PROCESS - FrozenOrderedSet((
    "builtins.print",
    "builtins.input",
    "os.getenv",
    "os.getenvb",
))
PATH_CONTEXT: Final = FrozenOrderedSet((
    "pathlib.Path.absolute",
    "pathlib.Path.cwd",
    "pathlib.Path.expanduser",
    "pathlib.Path.home",
))
EXTERNAL_IO: Final = APIS | PROGRAMS | PROCESS | PATH_CONTEXT
GUIDANCE: Final = Guided(
    note="keep process inputs in the interface and move other I/O to a store",
    topic=Topic.FUNCTIONS,
)


def shell_root(project: Pyproject) -> str | None:
    root = project.tools.import_linter.root_package
    if root is None:
        return None
    if any(
        contract.layer_settings.layers == LAYERS
        and contract.layer_settings.coverage is LayerCoverage.EXHAUSTIVE
        and root in contract.containers
        for contract in layer_contracts(project)
    ):
        return f"{root}.shell"
    return None


def inside(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(f"{prefix}.")


def owner(api: str) -> str:
    if api in PROCESS:
        return "interface"
    if api.startswith("sqlite3."):
        return "database store"
    if api in PROGRAMS or api.startswith((
        "subprocess.",
        "os.exec",
        "os.spawn",
    )):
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
        yield from FrozenOrderedSet(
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
    if members := FrozenList(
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
    modules = FrozenOrderedSet(imports.source(path).module for path in sources)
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
    dependencies = FrozenOrderedSet(
        store_imports(sources, infrastructure=infrastructure)
    )
    for path, tree in sources.items():
        module = imports.source(path).module
        if not inside(str(module), shared) or (
            str(module) == shared and not tree.body
        ):
            continue
        stores = FrozenOrderedSet(
            name for name, target in dependencies if target == module
        )
        if len(stores) >= MIN_STORES:
            continue
        yield Finding(
            rule=SHARED_STORES,
            path=path,
            message=shared_message(stores),
        )


def inspect_shell(
    project: Pyproject,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Outcome:
    shell = shell_root(project)
    if shell is None:
        return reported(())
    trees = FrozenOrderedDict(
        (path, parsed.value)
        for path, text in sources.items()
        if inside(str(imports.source(path).module), shell)
        and isinstance(
            (parsed := parsed_module(text, filename=path.as_posix())), Ok
        )
    )
    return reported(
        FrozenList((
            *io_findings(trees, shell=shell),
            *shared_findings(trees, infrastructure=f"{shell}.infrastructure"),
        ))
    )
