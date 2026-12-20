from functools import partial
from pathlib import Path, PurePosixPath
from sys import executable, path, stderr, stdout
from typing import Final, TypedDict, assert_never
lazy from collections.abc import Iterator

from grimp import ImportGraph, build_graph
from grimp.exceptions import GrimpException
from std.codec import Toml, TomlValue, Utf8
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.command import executed
from std.effect import Steps, do, effect
from std.files import FileKind, file_kind
from std.result import Err, Ok, Result, catching
from std.schema import Malformed

from checks.languages.judging import readable
from checks.runtime.adapters import offload

TIERS: Final = FrozenList(("interfaces", "application", "infrastructure"))
PROJECT: Final = PurePosixPath("pyproject.toml")
SCAN: Final = """\
from sys import argv
from checks.languages.architecture import main

_, source, package = argv
raise SystemExit(main(source, package=package))
"""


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


def edges(graph: ImportGraph, *, core: str) -> Iterator[str]:
    links = FrozenOrderedSet(
        (collapsed(importer, core=core), collapsed(imported, core=core))
        for importer in graph.modules
        for imported in graph.find_modules_directly_imported_by(importer)
    )
    yield from (
        f"  {node(importer)} --> {node(imported)}"
        for importer, imported in sorted(links)
        if importer != imported
    )


def mermaid(graph: ImportGraph, *, package: str) -> str:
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
        match await file_kind(marker):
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


def scanner_error(error: OSError) -> Malformed:
    return failure(f"architecture could not launch scanner: {error}")


@do
def diagram(folder: Path) -> Steps[str, Malformed]:
    text = yield from offload(partial(readable, folder, path=PROJECT))
    project = yield from Toml(Pyproject).parse(text or "")
    package = yield from project_root(project)
    source = yield from source_root(folder, package=package)
    rendered = yield from render(source, package=package)
    return rendered


@effect
async def render(source: Path, *, package: str) -> Result[str, Malformed]:
    command = (executable, "-I", "-c", SCAN, str(source), package)
    match await executed(command):
        case Err(error):
            return Err(scanner_error(error))
        case result:
            finished = result.value
    if finished.status:
        match Utf8.parse(finished.stderr):
            case Err(error):
                return Err(error)
            case message:
                return Err(
                    failure(
                        f"architecture could not scan {package}: {message.value.strip()}"
                    )
                )
    match Utf8.parse(finished.stdout):
        case Ok(text):
            return Ok(normalized(text))
        case malformed:
            return Err(malformed.error)


def normalized(text: str) -> str:
    return text.replace("\r\n", "\n")


@catching(GrimpException)
def scan(package: str) -> ImportGraph:
    return build_graph(package, cache_dir=None)


def main(source: str, *, package: str) -> int:
    path.insert(0, source)
    match result := scan(package):
        case Ok(graph):
            _ = stdout.write(mermaid(graph, package=package))
            return 0
        case Err(problem):
            _ = stderr.write(f"{problem}\n")
            return 1
        case _:
            assert_never(result)
