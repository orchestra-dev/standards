from pathlib import Path, PurePosixPath
from sys import executable

import pygit2
from checks.base.mutation import Candidate
from checks.base.values import Passed, Reason
from checks.runtime.git import git
from checks.runtime.process import SUBPROCESSES
from librarian.core.hermetic import (
    EnvironmentFailed,
    Scratch,
    TreeRun,
    tree_run,
)
from librarian.core.verification import ScopeName
from librarian.shell.application import Librarian
from standards_testkit.helpers import GIT, ok
from standards_testkit.runner import write
from standards_testkit.shells import context, declared
from standards_testkit.verdicts import ran
from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, to
from std.result import raised
from std.runtime import run
lazy from checks.plan.declaration import Context

from standards_python.languages.mutmut_recording import recorded_coverage


def recording_project(project: Path) -> pygit2.Repository:
    repository = pygit2.init_repository(str(project))
    write(project / ".gitignore", text="__pycache__/\nignored-only\n")
    write(
        project / "pyproject.toml",
        text='[project]\nname = "sample"\nversion = "0.1.0"\nrequires-python = ">=3.15"\n\n[tool.pytest]\npythonpath = ["."]\n',
    )
    write(
        project / "uv.lock",
        text="""version = 1
revision = 5
requires-python = ">=3.15"

[[package]]
name = "sample"
version = "0.1.0"
source = { virtual = "." }
""",
    )
    write(project / "demo.py", text="def value():\n    return 42\n")
    write(
        project / "tests/conftest.py",
        text="""\
from pathlib import Path

import pytest
from hypothesis import settings

settings.register_profile("full", max_examples=3, derandomize=False, deadline=None)

@pytest.fixture
def project_value():
    return 42


def pytest_collection_modifyitems():
    assert not Path("checkout-only").exists()
    assert not Path("ignored-only").exists()
""",
    )
    write(
        project / "tests/test_demo.py",
        text="""\
from pathlib import Path

import pygit2
import pytest
from hypothesis import settings

from demo import value


@pytest.mark.parametrize("n", [42], ids=["answer"])
def test_value(n):
    assert value() == n


def test_other(project_value, tmp_path):
    assert project_value == 42
    assert pygit2.discover_repository(str(tmp_path)) is None
    assert not Path("checkout-only").exists()
    assert not Path("ignored-only").exists()
    assert settings.default.max_examples == 1000
    assert settings.default.derandomize
    assert settings.default.database is None
    assert settings.default.deadline is None
""",
    )
    write_nested_property(project)
    assert git(GIT, "add", ".", directory=str(project)).returncode == 0
    assert (
        git(GIT, "commit", "-qm", "demo", directory=str(project)).returncode
        == 0
    )
    (project / "checkout-only").touch()
    (project / "ignored-only").touch()
    return repository


def tracked_lease(repository: pygit2.Repository) -> TreeRun:
    assert repository.workdir is not None
    opening = Librarian.at(Path(repository.workdir), environment=GIT)
    library = raised(opening > run)
    assert library is not None
    tracked = raised(library.tree.syncing() > run)
    assert not isinstance(tracked, EnvironmentFailed)
    scratch = Scratch.within(
        PurePosixPath(tracked.root.parent / "runs" / "scratch")
    )
    for folder in scratch.folders():
        Path(folder).mkdir(parents=True)
    venv = PurePosixPath(Path(executable).parent.parent)
    return tree_run(
        PurePosixPath(tracked.root),
        venv=venv,
        scratch=scratch,
        plugins=None,
    )


def assert_requested_tests(begun: Context) -> None:
    selected = (
        "tests/nested/test_nested.py::test_nested",
        "tests/test_demo.py::test_other",
        "tests/test_demo.py::test_value",
    )
    missing = "tests/test_demo.py::missing"
    verdict = ran(
        declared("python", check="test", given=begun),
        given=begun,
        selected=(*selected, missing),
    )
    assert verdict.status == Passed()
    assert verdict.unrun == FrozenOrderedDict((
        missing,
        Reason(text=f"pytest collects no test {missing}"),
    ))


def test_the_test_recorder_attests_hits_and_collection_for_its_snapshot(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    repository = recording_project(project)
    lease = tracked_lease(repository)
    environment = FrozenOrderedDict.of({
        "XDG_CACHE_HOME": str(tmp_path / "cache")
    })
    logs = tmp_path / "logs"
    logs.mkdir()
    begun = amend(
        context(
            project, environment=environment, tools=SUBPROCESSES, logs=logs
        ),
        to(
            Context,
            test_tree=lease,
        ),
    )
    assert_requested_tests(begun)
    candidates = (
        Candidate(
            key="value_1",
            scope=ScopeName("demo.py::value"),
            replaced="42",
            replacement="43",
        ),
    )
    coverage = recorded_coverage(begun, candidates)
    found = ok(coverage > run(core_limit=1))
    assert found is not None
    assert found.profile == "standards-full"
    assert found.collected == FrozenOrderedSet(
        "tests/nested/test_nested.py::test_nested",
        "tests/test_demo.py::test_other",
        "tests/test_demo.py::test_value[answer]",
    )
    assert found.tests.get("value_1") == (
        "tests/test_demo.py::test_value[answer]",
    )

    write(project / "demo.py", text="def value():\n    return 43\n")
    after_edit = recorded_coverage(
        context(project, environment=environment), candidates
    )
    assert ok(after_edit > run(core_limit=1)) is None


def write_nested_property(project: Path) -> None:
    write(
        project / "tests/nested/conftest.py",
        text="""\
from hypothesis import settings

settings.register_profile("full", max_examples=6, derandomize=False)
""",
    )
    write(
        project / "tests/nested/test_nested.py",
        text="""\
from hypothesis import given, settings, strategies as st


@settings(print_blob=True)
@given(st.integers())
def test_nested(number):
    assert isinstance(number, int)
    assert settings.default.max_examples == 1000
    assert settings.default.derandomize
""",
    )
