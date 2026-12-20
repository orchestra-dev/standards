from pathlib import Path, PurePosixPath

import pytest
from standards_testkit.helpers import ok
from standards_testkit.shells import shell
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenOrderedDict
from std.result import Err, Ok
from std.schema import Malformed

from checks.cli import commanded
from checks.languages.architecture import diagram
from checks.languages.documentation import budgeted, generate, markdown_digest
from checks.rules.docs.doc_links import scope_of
from tests.web_fixtures import web_fixture


def test_architecture_draws_importer_to_imported_and_collapses_core(
    tmp_path: Path,
) -> None:
    package = tmp_path / "src" / "example_app"
    shell = package / "shell"
    interfaces = shell / "interfaces"
    interfaces.mkdir(parents=True)
    core = package / "core"
    core.mkdir()
    for folder in (package, shell, interfaces, core):
        _ = (folder / "__init__.py").write_text("")
    _ = (interfaces / "cli.py").write_text(
        "from example_app.shell import application\n"
    )
    _ = (shell / "application.py").write_text(
        "from example_app.core import decisions\n"
    )
    _ = (core / "decisions.py").write_text("")
    _ = (tmp_path / "pyproject.toml").write_text(
        '[tool.importlinter]\nroot_package = "example_app"\n',
    )
    first = diagram(tmp_path)
    assert isinstance(first, Ok)
    assert first == diagram(tmp_path)
    assert "subgraph interfaces" in first.value
    assert "subgraph application" in first.value
    assert (
        "node_example_uapp_pshell_pinterfaces_pcli --> node_example_uapp_pshell_papplication"
        in first.value
    )
    assert (
        "node_example_uapp_pshell_papplication --> node_example_uapp_pcore"
        in first.value
    )
    assert "decisions" not in first.value


def test_rewriting_and_checking_a_diagram_share_the_same_source(
    tmp_path: Path,
) -> None:
    module = "src/example_app/shell.py"
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": '[tool.importlinter]\nroot_package = "example_app"\n',
            "src/example_app/__init__.py": "",
            "src/example_app/core.py": "",
            module: "from example_app import core\n",
            "README.md": ("prose\n" * 20)
            + web_fixture(
                "test_architecture/rewriting-and-checking-a-diagram-share-the-same-source-root.html"
            )
            + web_fixture(
                "test_architecture/rewriting-and-checking-a-diagram-share-the-same-source-root-3.html"
            ),
        }),
    )
    readme = root / "README.md"
    scope = scope_of((PurePosixPath("README.md"),), prefix=PurePosixPath())
    assert ok(generate(root, name="architecture")) == ("README.md",)
    first = readme.read_bytes()
    assert ok(generate(root, name="architecture")) == ()
    assert readme.read_bytes() == first
    assert ok(budgeted(root, scope=scope)).status == 0
    current = ok(markdown_digest(root, scope=scope))

    _ = (root / module).write_text("")
    assert ok(markdown_digest(root, scope=scope)) != current
    assert any(
        "checks generate architecture" in finding.message
        for finding in ok(budgeted(root, scope=scope)).findings
    )
    assert readme.read_bytes() == first


def test_the_generator_skips_fixture_and_specification_diagrams(
    tmp_path: Path,
) -> None:
    markers = web_fixture(
        "test_architecture/the-generator-skips-fixture-and-specification-diagrams-markers.html"
    )
    root = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": 'specs = "docs"\nfixtures = ["tests/data"]\n',
            "pyproject.toml": '[tool.importlinter]\nroot_package = "example_app"\n',
            "src/example_app/__init__.py": "",
            "docs/design.md": markers,
            "tests/data/README.md": markers,
            "README.md": markers,
        }),
    )
    command = ("generate", "architecture")
    assert commanded(shell(root), given=command) == 0
    first = (root / "README.md").read_bytes()
    assert b"mermaid" in first
    assert commanded(shell(root), given=command) == 0
    assert (root / "README.md").read_bytes() == first
    assert (root / "docs/design.md").read_text() == markers
    assert (root / "tests/data/README.md").read_text() == markers


def test_architecture_requires_a_valid_root_package(tmp_path: Path) -> None:
    _ = (tmp_path / "pyproject.toml").write_text(
        '[tool.importlinter]\nroot_package = "example.invalid"\n'
    )
    assert diagram(tmp_path) == Err(
        Malformed(
            message="architecture requires [tool.importlinter] root_package"
        )
    )


def test_architecture_reports_a_sources_syntax_error(tmp_path: Path) -> None:
    package = tmp_path / "example_app"
    package.mkdir()
    _ = (package / "__init__.py").write_text("from example_app import (\n")
    _ = (tmp_path / "pyproject.toml").write_text(
        '[tool.importlinter]\nroot_package = "example_app"\n'
    )
    match diagram(tmp_path):
        case Err(Malformed(message=message)):
            assert message.startswith(
                "architecture could not scan example_app:"
            )
            assert "Syntax error" in message
        case _:
            pytest.fail("expected the invalid package to fail")
