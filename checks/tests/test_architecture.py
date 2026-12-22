from pathlib import Path

import pytest
from std import runtime
from std.result import Err, Ok
from std.schema import Malformed

from checks.languages.architecture import diagram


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
    first = diagram(tmp_path) > runtime.run
    assert isinstance(first, Ok)
    assert first == (diagram(tmp_path) > runtime.run)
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


def test_architecture_requires_a_valid_root_package(tmp_path: Path) -> None:
    _ = (tmp_path / "pyproject.toml").write_text(
        '[tool.importlinter]\nroot_package = "example.invalid"\n'
    )
    assert (diagram(tmp_path) > runtime.run) == Err(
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
    match diagram(tmp_path) > runtime.run:
        case Err(Malformed(message=message)):
            assert message.startswith(
                "architecture could not scan example_app:"
            )
            assert "Syntax error" in message
        case _:
            pytest.fail("expected the invalid package to fail")


def test_a_broken_source_link_is_reported_before_trying_another_root(
    tmp_path: Path,
) -> None:
    package = tmp_path / "src" / "example"
    package.mkdir(parents=True)
    marker = package / "__init__.py"
    marker.symlink_to(marker.name)
    flat = tmp_path / "example"
    flat.mkdir()
    _ = (flat / "__init__.py").write_text("")
    _ = (tmp_path / "pyproject.toml").write_text(
        '[tool.importlinter]\nroot_package = "example"\n'
    )
    match diagram(tmp_path) > runtime.run:
        case Err(Malformed(message=message)):
            assert str(marker) in message
        case _:
            pytest.fail("the input error must stop discovery")
