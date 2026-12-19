from pathlib import Path, PurePosixPath
from sys import executable, path, stderr, stdout
from typing import Final, TypedDict, assert_never
lazy from collections.abc import Iterator

from grimp import ImportGraph, build_graph
from grimp.exceptions import GrimpException
from std.codec import as_type, toml
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.files import FileKind, file_kind
from std.result import Err, Ok, Result, Steps, catching, do
from std.runtime import run
from std.schema import Malformed

from checks.languages.judging import readable
from checks.runtime import process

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


class ImportLinter(TypedDict, total=False, extra_items=toml.Value):
    root_package: str


class Tools(TypedDict, total=False, extra_items=toml.Value):
    importlinter: ImportLinter


class Pyproject(TypedDict, total=False, extra_items=toml.Value):
    tool: Tools


def project_root(project: Pyproject) -> str | None:
    match project:
        case {"tool": {"importlinter": {"root_package": package}}} if (
            package.isidentifier()
        ):
            return package
        case _:
            return None


def source_root(folder: Path, *, package: str) -> Path | None:
    return next(
        (
            candidate
            for candidate in (folder / "src", folder)
            if run(file_kind(candidate / package / "__init__.py"), core_limit=1)
            == Ok(FileKind.REGULAR)
        ),
        None,
    )


def failure(message: str) -> Malformed:
    return Malformed(message=message)


@do
def diagram(folder: Path) -> Steps[str, Malformed]:
    text = yield from readable(folder, path=PROJECT)
    project = yield from as_type[toml.Text[Pyproject]](text or "")
    package = project_root(project)
    rendered = yield from render(folder, package=package)
    return rendered


def render(folder: Path, *, package: str | None) -> Result[str, Malformed]:
    if package is None:
        return Err(
            failure("architecture requires [tool.importlinter] root_package")
        )
    match source_root(folder, package=package):
        case None:
            return Err(
                failure(f"architecture cannot find source package {package}")
            )
        case source:
            pass
    result = process.run(executable, "-I", "-c", SCAN, str(source), package)
    if result.returncode:
        return Err(
            failure(
                f"architecture could not scan {package}: {result.stderr.strip()}"
            )
        )
    return Ok(result.stdout)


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
