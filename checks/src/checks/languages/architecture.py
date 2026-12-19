import sys
from pathlib import Path, PurePosixPath
from typing import Final, TypedDict
lazy from collections.abc import Iterator

from grimp import ImportGraph, build_graph
from std.codec import as_type, toml
from std.collections import FrozenList, FrozenOrderedSet
from std.result import Err, Ok, Result, Steps, do
from std.schema import Malformed

from checks.languages.judging import readable
from checks.runtime.process import run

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


def declarations(
    modules: FrozenOrderedSet[str], *, package: str
) -> Iterator[str]:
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
        if members:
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
            if (candidate / package / "__init__.py").is_file()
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
    if (source := source_root(folder, package=package)) is None:
        return Err(
            failure(f"architecture cannot find source package {package}")
        )
    result = run(
        sys.executable,
        "-I",
        "-m",
        "checks.languages.architecture",
        str(source),
        package,
    )
    if result.returncode:
        return Err(
            failure(
                f"architecture could not scan {package}: {result.stderr.strip()}"
            )
        )
    return Ok(result.stdout)


def main(source: str, *, package: str) -> None:
    sys.path.insert(0, source)
    graph = build_graph(package, cache_dir=None)
    _ = sys.stdout.write(mermaid(graph, package=package))


if __name__ == "__main__":
    main(sys.argv[1], package=sys.argv[2])
