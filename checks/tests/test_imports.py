from ast import If, ImportFrom, parse
from pathlib import PurePosixPath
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
from checks.base.modules import ModuleName, module_name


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
    (node,) = parse(text).body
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
    (inner,) = nested.body
    origin = ModuleSource(module=module_name("app.core"))
    assert FrozenList(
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
            members=FrozenList(map(module_name, ("app.d.e", "app.d.f"))),
        ),
    )


def test_a_name_has_its_first_part_as_its_top() -> None:
    assert (module_name("a.b.c").top(), module_name("").top()) == ("a", "")


def test_language_checks_leave_std_runtime_to_the_runner() -> None:
    runtime = module_name("std.runtime")
    roots = (
        STANDARDS / "checks" / "src",
        *(STANDARDS / "packages").glob("*/src"),
    )
    files = FrozenList(
        path for root in roots for path in root.glob("*/languages/**/*.py")
    )
    assert_no_imports(
        files, forbidden=runtime, reason="must return its work to the runner"
    )


def assert_no_imports(
    files: OrderedSequence[Path],
    *,
    forbidden: ModuleName,
    reason: str,
) -> None:
    assert files
    for path in files:
        relative = PurePosixPath(path.relative_to(STANDARDS))
        tree = parse(path.read_text(encoding="utf-8"), filename=str(relative))
        for line in imported(tree, origin=source(relative)):
            assert not any(
                name.within(forbidden) for name in (line.module, *line.members)
            ), f"{relative}:{line.statement.lineno} {reason}"


def test_standards_uses_librarian_without_importing_its_stores() -> None:
    private = module_name("librarian.shell.infrastructure")
    projects = (STANDARDS / "checks", *(STANDARDS / "packages").glob("*"))
    roots = (
        project / folder
        for project in projects
        for folder in ("src", "tests", "tools", "build_backend")
    )
    files = FrozenList(path for root in roots for path in root.rglob("*.py"))
    assert_no_imports(
        files, forbidden=private, reason="must use Librarian's public API"
    )
