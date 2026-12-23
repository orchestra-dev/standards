from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, TypedDict
lazy from collections.abc import Iterator

from librarian.shell.python_symbols import package_imports
from std import blocking
from std.codec import Toml, TomlValue
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.effect import Steps, do, effect
from std.files import FileKind, file_kind
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from librarian.core.python_bindings import ModuleImports

from checks.languages.judging import readable

TIERS: Final = FrozenList(("interfaces", "application", "infrastructure"))
PROJECT: Final = PurePosixPath("pyproject.toml")


def within(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(f"{prefix}.")


def collapsed(module: str, *, core: str) -> str:
    return core if within(module, core) else module


def node(module: str) -> str:
    return "node_" + module.replace("_", "_u").replace(".", "_p")


def tier(module: str, *, package: str) -> str | None:
    return next(
        (name for name in TIERS if within(module, f"{package}.shell.{name}")),
        None,
    )


def declarations(modules: OrderedSet[str], *, package: str) -> Iterator[str]:
    yield from (
        f'  {node(module)}["{module}"]'
        for module in modules
        if tier(module, package=package) is None
    )
    for name in TIERS:
        members = FrozenList(
            module
            for module in modules
            if tier(module, package=package) == name
        )
        if not members:
            continue
        yield f"  subgraph {name}"
        yield from (f'    {node(module)}["{module}"]' for module in members)
        yield "  end"


def edges(graph: ModuleImports, *, core: str) -> Iterator[str]:
    links = FrozenOrderedSet(
        (collapsed(importer, core=core), collapsed(imported, core=core))
        for importer, imported in graph.links
    )
    yield from (
        f"  {node(importer)} --> {node(imported)}"
        for importer, imported in sorted(links)
        if importer != imported
    )


def mermaid(graph: ModuleImports, *, package: str) -> str:
    core = f"{package}.core"
    modules = FrozenOrderedSet(
        sorted(collapsed(module, core=core) for module in graph.modules)
    )
    return "\n".join((
        "```mermaid",
        "flowchart TD",
        *declarations(modules, package=package),
        *edges(graph, core=core),
        "```",
        "",
    ))


class ImportLinter(TypedDict, total=False, extra_items=TomlValue):
    root_package: str


class Tools(TypedDict, total=False, extra_items=TomlValue):
    importlinter: ImportLinter


class Pyproject(TypedDict, total=False, extra_items=TomlValue):
    tool: Tools


def project_root(project: Pyproject) -> Result[str, Malformed]:
    match project:
        case {"tool": {"importlinter": {"root_package": package}}} if (
            package.isidentifier()
        ):
            return Ok(package)
        case _:
            return Err(
                failure(
                    "architecture requires [tool.importlinter] root_package"
                )
            )


@effect
async def source_root(folder: Path, *, package: str) -> Result[Path, Malformed]:
    for candidate in (folder / "src", folder):
        marker = candidate / package / "__init__.py"
        match await (marker >> file_kind):
            case Ok(FileKind.REGULAR):
                return Ok(candidate)
            case Err(FileNotFoundError() | NotADirectoryError()):
                pass
            case Err(error):
                return Err(failure(f"{error}"))
            case _:
                pass
    return Err(failure(f"architecture cannot find source package {package}"))


def failure(message: str) -> Malformed:
    return Malformed(message=message)


@do
def diagram(folder: Path) -> Steps[str, Malformed]:
    text = yield from blocking.call(partial(readable, folder, path=PROJECT))
    project = yield from Toml(Pyproject).parse(text or "")
    package = yield from project_root(project)
    source = yield from source_root(folder, package=package)
    rendered = yield from render(source, package=package)
    return rendered


@effect
async def render(source: Path, *, package: str) -> Result[str, Malformed]:
    match await package_imports(source, package=package):
        case Ok(graph):
            return Ok(mermaid(graph, package=package))
        case Err(SyntaxError() as error):
            message = f"Syntax error {error}"
        case failed:
            message = str(failed.error)
    return Err(failure(f"architecture could not scan {package}: {message}"))
