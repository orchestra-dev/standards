from ast import Attribute, If, ImportFrom, Name, parse, walk
from pathlib import PurePosixPath
lazy from ast import Module
lazy from collections.abc import Iterator
lazy from pathlib import Path

from standards_testkit.helpers import STANDARDS
from std.collections import FrozenList
lazy from std.collections import OrderedSequence

from checks.base.imports import (
    ImportStatement,
    ModuleSource,
    PackageSource,
    imported,
    resolve,
    source,
)
from checks.base.modules import ModuleName, module_name, within


def test_a_source_names_the_module_its_path_holds() -> None:
    assert source(PurePosixPath("src/checks/base/imports.py")) == ModuleSource(
        module=module_name("checks.base.imports"),
    )
    assert source(
        PurePosixPath("src/checks/base/__init__.py")
    ) == PackageSource(
        module=module_name("checks.base"),
    )
    assert source(PurePosixPath("tests/test_core.py")) == ModuleSource(
        module=module_name("tests.test_core"),
    )
    assert source(PurePosixPath("tests/__init__.py")) == PackageSource(
        module=module_name("tests"),
    )
    assert source(PurePosixPath("tool.py")) == ModuleSource(
        module=module_name("tool")
    )
    assert source(PurePosixPath("lib/src/app.py")) == ModuleSource(
        module=module_name("lib.src.app")
    )


def first(text: str) -> ImportFrom:
    [node] = parse(text).body
    assert isinstance(node, ImportFrom)
    return node


def test_a_relative_import_resolves_against_its_module() -> None:
    module = ModuleSource(module=module_name("app.core.part"))
    package = PackageSource(module=module_name("app.core"))
    assert resolve(first("from os import path"), origin=module) == module_name(
        "os"
    )
    assert resolve(first("from . import x"), origin=module) == module_name(
        "app.core"
    )
    assert resolve(first("from .near import x"), origin=module) == module_name(
        "app.core.near"
    )
    assert resolve(first("from .. import x"), origin=module) == module_name(
        "app"
    )
    assert resolve(first("from ..far import x"), origin=module) == module_name(
        "app.far"
    )
    assert resolve(first("from . import x"), origin=package) == module_name(
        "app.core"
    )
    assert resolve(
        first("from .inner import x"), origin=package
    ) == module_name("app.core.inner")
    assert resolve(first("from .. import x"), origin=package) == module_name(
        "app"
    )
    assert resolve(first("from ...top import x"), origin=module) == module_name(
        "top"
    )


def test_every_import_yields_its_statement_module_and_members() -> None:
    tree = parse("import a.b, c\nif True:\n    from .d import e, f\n")
    plain, nested = tree.body
    assert isinstance(nested, If)
    [inner] = nested.body
    origin = ModuleSource(module=module_name("app.core"))
    assert FrozenList.of(
        imported(tree, origin=origin),
    ) == (
        ImportStatement(
            statement=plain,
            module=module_name("a.b"),
            members=FrozenList(),
        ),
        ImportStatement(
            statement=plain,
            module=module_name("c"),
            members=FrozenList(),
        ),
        ImportStatement(
            statement=inner,
            module=module_name("app.d"),
            members=FrozenList.of(map(module_name, ("app.d.e", "app.d.f"))),
        ),
    )


def test_a_name_has_its_first_part_as_its_top() -> None:
    assert (module_name("a.b.c").top(), module_name("").top()) == ("a", "")


def test_language_checks_leave_std_runtime_to_the_runner() -> None:
    runtime = FrozenList(module_name("std.runtime"))
    roots = (
        STANDARDS / "checks" / "src",
        *(STANDARDS / "packages").glob("*/src"),
    )
    files = FrozenList.of(
        path for root in roots for path in root.glob("*/languages/**/*.py")
    )
    for path, tree in parsed_sources(files):
        assert_no_imports(
            tree,
            path=path,
            forbidden=runtime,
            reason="must return its work to the runner",
        )


def parsed_sources(
    files: OrderedSequence[Path],
) -> Iterator[tuple[PurePosixPath, Module]]:
    assert files
    for path in files:
        relative = PurePosixPath(path.relative_to(STANDARDS))
        tree = parse(path.read_text(encoding="utf-8"), filename=str(relative))
        yield relative, tree


def assert_no_imports(
    tree: Module,
    *,
    path: PurePosixPath,
    forbidden: OrderedSequence[ModuleName],
    reason: str,
) -> None:
    for line in imported(tree, origin=source(path)):
        assert not any(
            within(name, roots=forbidden)
            for name in (line.module, *line.members)
        ), f"{path}:{line.statement.lineno} {reason}"


def test_standards_uses_librarian_without_importing_its_stores() -> None:
    private = FrozenList.of(
        map(
            module_name,
            (
                "grimp",
                "librarian.shell.infrastructure",
                "librarian.core.closures",
                "librarian.core.declared_reads",
                "librarian.core.edges",
                "librarian.core.fixtures",
                "librarian.core.graph",
                "librarian.core.holds.read_digests",
                "librarian.core.imports",
                "librarian.core.names",
                "librarian.core.reaches",
                "librarian.core.recordings.file_cases",
                "librarian.core.selection.select",
                "librarian.core.selection.used_symbols",
            ),
        )
    )
    projects = (STANDARDS / "checks", *(STANDARDS / "packages").glob("*"))
    roots = (
        project / folder
        for project in projects
        for folder in ("src", "tests", "tools", "build_backend")
    )
    files = FrozenList.of(path for root in roots for path in root.rglob("*.py"))
    for path, tree in parsed_sources(files):
        assert_no_imports(
            tree,
            path=path,
            forbidden=private,
            reason="must use Librarian's public API",
        )
        assert_public_queries(tree, path=path)


def assert_public_queries(tree: Module, *, path: PurePosixPath) -> None:
    for node in walk(tree):
        match node:
            case (
                Attribute(
                    value=Name(id="keys") | Attribute(attr="keys"),
                    attr="session" | "application",
                )
                | Attribute(
                    value=Name(id="codebase") | Attribute(attr="codebase"),
                    attr="snapshot",
                )
                | Attribute(
                    value=Name(id="librarian" | "library" | "session")
                    | Attribute(attr="session"),
                    attr="graph",
                )
            ):
                message = f"{path}:{node.lineno} must query Librarian through its public API"
                raise AssertionError(message)
            case _:
                pass
