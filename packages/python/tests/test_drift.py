from pathlib import PurePosixPath
from typing import Final

import pytest
from standards_testkit.drift import Drift, issues, refused
from standards_testkit.helpers import ok
from standards_testkit.snapshots import Snapshots
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence
from std.result import Err
lazy from checks.base.exceptions import Issue
lazy from checks.rules.repository.drift import Snapshot

from standards_python.languages.python import DECODERS
from standards_python.rules.drift import (
    PYTHON_STANDARD,
    python_drift,
    python_wanted,
)

snapshot: Final = Snapshots(decoders=DECODERS, want=python_wanted)


STANDARD_PYPROJECT: Final = """
[tool.ruff]
preview = true
[tool.ruff.lint]
select = ["ALL"]
ignore = ["D"]
[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101"]
[tool.ruff.lint.flake8-tidy-imports.banned-api]
"os.environ".msg = "x"
"sys.argv".msg = "y"
[tool.ruff.lint.pylint]
max-statements = 20
allow-magic-value-types = ["int"]
[tool.basedpyright]
typeCheckingMode = "all"
reportAny = "error"
[tool.pytest]
addopts = ["--a", "--b"]
[tool.mutmut]
pytest_add_cli_args = ["--m"]
[[tool.importlinter.contracts]]
type = "layers"
exhaustive = true
"""


PYTHON_STANDARDS: Final = FrozenOrderedDict.of({
    PYTHON_STANDARD: STANDARD_PYPROJECT,
})


def drifted(taken: Snapshot) -> FrozenList[Issue]:
    return ok(python_drift(taken))


def test_python_project_matching_the_standard_has_no_drift() -> None:
    project = FrozenOrderedDict.of({
        "pyproject.toml": STANDARD_PYPROJECT,
    })
    assert drifted(snapshot(project, PYTHON_STANDARDS)) == ()


def test_python_project_without_sections_reports_what_it_needs() -> None:
    found = drifted(
        snapshot(
            FrozenOrderedDict.of({"pyproject.toml": ""}), PYTHON_STANDARDS
        ),
    )
    assert found == issues(
        Drift(
            PurePosixPath("pyproject.toml"),
            "tool.pytest.addopts:--a",
            "tool.pytest.addopts lacks `--a`; fix: add `--a` to tool.pytest.addopts",
        ),
        Drift(
            PurePosixPath("pyproject.toml"),
            "tool.pytest.addopts:--b",
            "tool.pytest.addopts lacks `--b`; fix: add `--b` to tool.pytest.addopts",
        ),
        Drift(
            PurePosixPath("pyproject.toml"),
            "tool.mutmut.pytest_add_cli_args:--m",
            "tool.mutmut.pytest_add_cli_args lacks `--m`; fix: add `--m` to tool.mutmut.pytest_add_cli_args",
        ),
        Drift(
            PurePosixPath("pyproject.toml"),
            "tool.importlinter.layers",
            "tool.importlinter lacks an exhaustive layers contract; fix: add a `layers` contract with `exhaustive = true`",
        ),
    )


WEAK_PYPROJECT: Final = """
[tool.ruff]
exclude = ["a"]
extend-exclude = ["b"]
[tool.ruff.lint]
select = ["E"]
ignore = ["D", "E501"]
extend-ignore = ["F"]
extend-per-file-ignores = {"x" = ["F"]}
exclude = ["c"]
[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S101", "PLR2004"]
"src/**" = ["T201"]
[tool.ruff.lint.flake8-tidy-imports.banned-api]
"sys.argv".msg = "y"
[tool.basedpyright]
typeCheckingMode = "standard"
reportAny = false
reportUnknown = "warning"
strictListInference = true
exclude = ["d"]
ignore = ["e"]
[tool.pytest]
addopts = ["--b"]
[tool.mutmut]
do_not_mutate = ["x"]
only_mutate = ["y"]
do_not_mutate_patterns = ["z"]
pytest_add_cli_args = ["--m"]
[[tool.importlinter.contracts]]
type = "layers"
exhaustive = false
[[tool.importlinter.contracts]]
type = "forbidden"
exhaustive = true
"""


def test_python_project_that_weakens_every_check() -> None:
    project = FrozenOrderedDict.of({
        "pyproject.toml": WEAK_PYPROJECT,
    })
    found = drifted(snapshot(project, PYTHON_STANDARDS))
    lint = "tool.ruff.lint"
    pyright = "tool.basedpyright"
    path = PurePosixPath("pyproject.toml")
    assert found == issues(
        Drift(
            path,
            f"{lint}.select:ALL",
            f"{lint}.select lacks `ALL`; fix: add `ALL` to {lint}.select",
        ),
        Drift(
            path,
            f"{lint}.ignore:E501",
            f"{lint}.ignore adds `E501`; fix: remove `E501` from {lint}.ignore",
        ),
        Drift(
            path,
            f"{lint}.per-file-ignores.tests/**:PLR2004",
            f"{lint}.per-file-ignores.tests/** adds `PLR2004`; fix: remove `PLR2004` from {lint}.per-file-ignores.tests/**",
        ),
        Drift(
            path,
            f"{lint}.per-file-ignores.src/**:T201",
            f"{lint}.per-file-ignores.src/** adds `T201`; fix: remove `T201` from {lint}.per-file-ignores.src/**",
        ),
        Drift(
            path,
            f"{lint}.flake8-tidy-imports.banned-api:os.environ",
            f"{lint}.flake8-tidy-imports.banned-api lacks `os.environ`; fix: add `os.environ` to {lint}.flake8-tidy-imports.banned-api",
        ),
        Drift(
            path,
            f"{lint}.extend-ignore",
            f"{lint}.extend-ignore hides code from checks; fix: remove {lint}.extend-ignore",
        ),
        Drift(
            path,
            f"{lint}.extend-per-file-ignores",
            f"{lint}.extend-per-file-ignores hides code from checks; fix: remove {lint}.extend-per-file-ignores",
        ),
        Drift(
            path,
            f"{lint}.exclude",
            f"{lint}.exclude hides code from checks; fix: remove {lint}.exclude",
        ),
        Drift(
            path,
            "tool.ruff.exclude",
            "tool.ruff.exclude hides code from checks; fix: remove tool.ruff.exclude",
        ),
        Drift(
            path,
            "tool.ruff.extend-exclude",
            "tool.ruff.extend-exclude hides code from checks; fix: remove tool.ruff.extend-exclude",
        ),
        Drift(
            path,
            "tool.ruff.preview",
            "tool.ruff.preview is off; fix: set it to true",
        ),
        Drift(
            path,
            f"{pyright}.typeCheckingMode",
            f"{pyright}.typeCheckingMode is not `all`; fix: set it to `all`",
        ),
        Drift(
            path,
            f"{pyright}.reportUnknown",
            f"{pyright}.reportUnknown weakens a check; fix: remove {pyright}.reportUnknown",
        ),
        Drift(
            path,
            f"{pyright}.exclude",
            f"{pyright}.exclude hides code from checks; fix: remove {pyright}.exclude",
        ),
        Drift(
            path,
            f"{pyright}.ignore",
            f"{pyright}.ignore hides code from checks; fix: remove {pyright}.ignore",
        ),
        Drift(
            path,
            "tool.pytest.addopts:--a",
            "tool.pytest.addopts lacks `--a`; fix: add `--a` to tool.pytest.addopts",
        ),
        Drift(
            path,
            "tool.mutmut.do_not_mutate",
            "tool.mutmut.do_not_mutate hides code from checks; fix: remove tool.mutmut.do_not_mutate",
        ),
        Drift(
            path,
            "tool.mutmut.only_mutate",
            "tool.mutmut.only_mutate hides code from checks; fix: remove tool.mutmut.only_mutate",
        ),
        Drift(
            path,
            "tool.mutmut.do_not_mutate_patterns",
            "tool.mutmut.do_not_mutate_patterns hides code from checks; fix: remove tool.mutmut.do_not_mutate_patterns",
        ),
        Drift(
            path,
            "tool.importlinter.layers",
            "tool.importlinter lacks an exhaustive layers contract; fix: add a `layers` contract with `exhaustive = true`",
        ),
    )


def test_a_python_project_s_vulture_config_is_drift() -> None:
    project = FrozenOrderedDict.of({
        "pyproject.toml": STANDARD_PYPROJECT
        + '[tool.vulture]\nignore_names = ["_never_called"]\n',
    })
    assert drifted(snapshot(project, PYTHON_STANDARDS)) == refused((
        "pyproject.toml",
        "tool.vulture would take code out of unused, and vulture never reads it; fix: remove tool.vulture, or name the items it kept in an `unused` exception",
    ))


def test_a_python_file_s_all_is_drift() -> None:
    project = FrozenOrderedDict.of({
        "pyproject.toml": STANDARD_PYPROJECT,
        "src/ordered/extra.py": (
            'def never_called():\n    return 1\n\n\n__all__ = ("never_called",)\n'
        ),
    })
    assert drifted(snapshot(project, PYTHON_STANDARDS)) == refused((
        "src/ordered/extra.py",
        "__all__ would keep its names out of unused; fix: remove __all__, or name a library's public items in an `unused` exception",
    ))


def alias_drift(path: PurePosixPath, imports: str) -> FrozenList[Issue]:
    project = FrozenOrderedDict.of({
        "pyproject.toml": STANDARD_PYPROJECT,
        path.as_posix(): imports,
    })
    return drifted(snapshot(project, PYTHON_STANDARDS))


def test_only_a_top_level_same_name_import_is_an_interface_reexport() -> None:
    declared = STANDARD_PYPROJECT + (
        '\n[tool.standards]\ninterfaces = ["ordered.library"]\n'
    )
    project = FrozenOrderedDict.of({
        "pyproject.toml": declared,
        "src/ordered/library.py": (
            "from ordered.core import Read as Read\n"
            "def load():\n"
            "    from ordered.core import Write as Write\n"
        ),
        "src/ordered/other.py": "from ordered.core import Read as Read\n",
    })
    found = drifted(snapshot(project, PYTHON_STANDARDS))
    assert found == (
        *refused((
            "src/ordered/library.py",
            "`Write as Write` would keep Write out of unused; fix: import it without `as`, or name a library's public items in an `unused` exception",
        )),
        *refused((
            "src/ordered/other.py",
            "`Read as Read` would keep Read out of unused; fix: import it without `as`, or name a library's public items in an `unused` exception",
        )),
    )


def test_python_drift_ignores_layers_when_the_standard_has_none() -> None:
    standards = FrozenOrderedDict.of({
        PYTHON_STANDARD: "",
    })
    assert (
        drifted(
            snapshot(FrozenOrderedDict.of({"pyproject.toml": ""}), standards)
        )
        == ()
    )


@pytest.mark.parametrize(
    ("project", "expected"),
    FrozenList((
        ("[tool.ruff]\nline-length = 100\n", ()),
        (
            '[tool.ruff]\nline-length = 100\n[tool.ruff.lint.per-file-ignores]\n"t/**" = ["S101"]\n',
            (
                Drift(
                    PurePosixPath("pyproject.toml"),
                    "tool.ruff.lint.per-file-ignores.t/**:S101",
                    "tool.ruff.lint.per-file-ignores.t/** adds `S101`; fix: remove `S101` from tool.ruff.lint.per-file-ignores.t/**",
                ),
            ),
        ),
    )),
)
def test_ruff_settings_either_side_leaves_out_are_empty(
    project: str,
    expected: OrderedSequence[Drift],
) -> None:
    standards = FrozenOrderedDict.of({
        PYTHON_STANDARD: "[tool.ruff]\nline-length = 88\n",
    })
    found = python_drift(
        snapshot(FrozenOrderedDict.of({"pyproject.toml": project}), standards),
    )
    assert ok(found) == issues(*expected)


def test_a_malformed_python_standard_is_named() -> None:
    standards = FrozenOrderedDict.of({
        PYTHON_STANDARD: "[tool.ruff]\npreview = 1\n",
    })
    found = python_drift(
        snapshot(FrozenOrderedDict.of({"pyproject.toml": ""}), standards),
    )
    assert isinstance(found, Err)
    assert "config/pyproject.toml" in found.error.message


def test_a_pyw_script_s_all_and_aliases_are_drift() -> None:
    project = FrozenOrderedDict.of({
        "pyproject.toml": STANDARD_PYPROJECT,
        "tools/run.pyw": "import os as os\n__all__ = ()\n",
    })
    found = drifted(snapshot(project, PYTHON_STANDARDS))
    assert FrozenList(issue.location for issue in found) == (
        "tools/run.pyw",
        "tools/run.pyw",
    )


def test_ruff_lists_one_side_leaves_out_are_empty() -> None:
    standards = FrozenOrderedDict.of({
        PYTHON_STANDARD: '[tool.ruff.lint]\nselect = ["E"]\n',
    })
    project = FrozenOrderedDict.of({
        "pyproject.toml": '[tool.ruff.lint]\nignore = ["D"]\n',
    })
    assert drifted(snapshot(project, standards)) == issues(
        Drift(
            PurePosixPath("pyproject.toml"),
            "tool.ruff.lint.select:E",
            "tool.ruff.lint.select lacks `E`; fix: add `E` to tool.ruff.lint.select",
        ),
        Drift(
            PurePosixPath("pyproject.toml"),
            "tool.ruff.lint.ignore:D",
            "tool.ruff.lint.ignore adds `D`; fix: remove `D` from tool.ruff.lint.ignore",
        ),
    )


def alias_issue(path: PurePosixPath, name: str, alias: str) -> tuple[str, str]:
    return (
        path.as_posix(),
        f"`{name} as {alias}` would keep {name} out of unused; fix: import it without `as`, or name a library's public items in an `unused` exception",
    )


def test_a_redundant_alias_in_a_package_s_init_is_drift() -> None:
    path = PurePosixPath("src/ordered/__init__.py")
    found = alias_drift(
        path,
        "from .extra import never_called as never_called\n",
    )
    assert found == refused(alias_issue(path, "never_called", "never_called"))


def test_a_redundant_alias_of_a_module_is_drift() -> None:
    found = alias_drift(
        PurePosixPath("src/ordered/extra.py"), "import json as json\n"
    )
    assert found == refused(
        alias_issue(PurePosixPath("src/ordered/extra.py"), "json", "json")
    )


def test_a_renaming_alias_in_a_package_s_init_is_refused() -> None:
    path = PurePosixPath("src/ordered/__init__.py")
    found = alias_drift(path, "from .extra import never_called as nc\n")
    assert found == refused(alias_issue(path, "never_called", "nc"))


def test_a_renaming_alias_of_a_module_in_a_package_s_init_is_refused() -> None:
    found = alias_drift(
        PurePosixPath("__init__.py"), "import json as encoding\n"
    )
    assert found == refused(
        alias_issue(PurePosixPath("__init__.py"), "json", "encoding")
    )


def test_a_renaming_alias_a_package_s_init_reads_is_not_drift() -> None:
    found = alias_drift(
        PurePosixPath("src/ordered/__init__.py"),
        (
            "from collections.abc import Set as AbstractSet\n\n\n"
            "class Ordered(AbstractSet[int]):\n    pass\n"
        ),
    )
    assert found == refused()


def test_a_renaming_alias_outside_a_package_s_init_is_not_drift() -> None:
    for path in (
        PurePosixPath("src/ordered/extra.py"),
        PurePosixPath("src/ordered/not__init__.py"),
    ):
        found = alias_drift(path, "import json as encoding\n")
        assert found == refused()


def pylint_drift(pylint: str) -> FrozenList[Issue]:
    project = FrozenOrderedDict.of({
        "pyproject.toml": STANDARD_PYPROJECT.replace(
            "max-statements = 20\n",
            pylint,
        ),
    })
    return drifted(snapshot(project, PYTHON_STANDARDS))


def test_a_max_statements_above_the_profile_is_drift() -> None:
    key = "tool.ruff.lint.pylint.max-statements"
    assert pylint_drift("max-statements = 21\n") == issues(
        Drift(
            PurePosixPath("pyproject.toml"),
            key,
            f"{key} is above 20; fix: set it to at most 20",
        ),
    )


def test_a_max_statements_at_or_under_the_profile_is_not_drift() -> None:
    for pylint in ("max-statements = 20\n", "max-statements = 12\n", ""):
        assert pylint_drift(pylint) == ()


def test_standard_shell_profile_checks_its_contracts_for_the_project_package() -> (
    None
):
    profile = (
        '[tool.importlinter]\nroot_package = "app"\n'
        '[[tool.importlinter.contracts]]\ntype = "layers"\n'
        'containers = ["app"]\nlayers = ["(__main__)", "shell", "core"]\n'
        "exhaustive = true\n"
        '[[tool.importlinter.contracts]]\nname = "interfaces reach infrastructure only through the application"\n'
        'type = "forbidden"\nsource_modules = ["app.shell.interfaces"]\n'
        'forbidden_modules = ["app.shell.infrastructure"]\n'
        "allow_indirect_imports = true\nas_packages = false\n"
        'unmatched_ignore_imports_alerting = "warn"\n'
    )
    standard = FrozenOrderedDict.of({PYTHON_STANDARD: profile})
    matching = profile.replace('"app"', '"sample"').replace('"app.', '"sample.')
    weak = matching.replace(
        "allow_indirect_imports = true", "allow_indirect_imports = false"
    )
    assert (
        drifted(
            snapshot(
                FrozenOrderedDict.of({"pyproject.toml": matching}), standard
            )
        )
        == ()
    )
    string_flags = matching.replace(
        'allow_indirect_imports = true\nas_packages = false\nunmatched_ignore_imports_alerting = "warn"',
        'allow_indirect_imports = "TRUE"\nas_packages = "False"\nunmatched_ignore_imports_alerting = " warn "',
    )
    assert (
        drifted(
            snapshot(
                FrozenOrderedDict.of({"pyproject.toml": string_flags}), standard
            )
        )
        == ()
    )
    found = drifted(
        snapshot(FrozenOrderedDict.of({"pyproject.toml": weak}), standard)
    )
    assert any(
        "interfaces reach infrastructure only through the application"
        in issue.message
        for issue in found
    )


def test_contract_drift_names_only_the_missing_shell_container() -> None:
    layers = (
        '[tool.importlinter]\nroot_package = "app"\n'
        '[[tool.importlinter.contracts]]\ntype = "layers"\n'
        'containers = ["app"]\nlayers = ["(__main__)", "shell", "core"]\n'
        "exhaustive = true\n"
    )
    boundary = (
        '[[tool.importlinter.contracts]]\nname = "stores stand alone"\n'
        'type = "independence"\nmodules = ["app.shell.infrastructure.*"]\n'
    )
    standard = FrozenOrderedDict.of({PYTHON_STANDARD: layers + boundary})
    shared = (
        '[[tool.importlinter.contracts]]\ntype = "layers"\n'
        'containers = ["app"]\nlayers = ["commands", "shell", "core"]\n'
    )
    project = (
        layers.replace('["app"]', '["app.first", "app.second"]')
        + shared
        + boundary.replace("app.shell", "app.first.shell")
    )
    (missing,) = drifted(
        snapshot(FrozenOrderedDict.of({"pyproject.toml": project}), standard)
    )
    assert "app.second" in missing.message
    assert "app.second" in missing.rule
    complete = project + boundary.replace("app.shell", "app.second.shell")
    assert (
        drifted(
            snapshot(
                FrozenOrderedDict.of({"pyproject.toml": complete}), standard
            )
        )
        == ()
    )


def test_a_different_exhaustive_profile_keeps_its_own_layout() -> None:
    standard = FrozenOrderedDict.of({PYTHON_STANDARD: STANDARD_PYPROJECT})
    alternative = STANDARD_PYPROJECT + 'layers = ["cli", "runtime", "rules"]\n'
    assert (
        drifted(
            snapshot(
                FrozenOrderedDict.of({"pyproject.toml": alternative}), standard
            )
        )
        == ()
    )
