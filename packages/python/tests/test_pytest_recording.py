from pathlib import Path
from sys import executable

import pygit2
from checks.base.mutation import Candidate
from checks.base.values import ScopeName
from checks.runtime.git import git
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import GIT
from standards_testkit.runner import write
from standards_testkit.shells import context
from std.collections import FrozenOrderedDict, FrozenOrderedSet

from standards_python.languages.mutmut_recording import (
    recorded_coverage,
    recording_run,
)
from standards_python.languages.python import RECORDER


def test_the_test_recorder_attests_hits_and_collection_for_its_snapshot(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    _ = pygit2.init_repository(str(project))
    write(project / ".gitignore", text="__pycache__/\n")
    write(project / "demo.py", text="def value():\n    return 42\n")
    write(
        project / "tests/conftest.py",
        text="""\
import pytest
from hypothesis import settings

settings.register_profile("full", max_examples=3, derandomize=False, deadline=None)

@pytest.fixture
def project_value():
    return 42
""",
    )
    write(
        project / "tests/test_demo.py",
        text="""\
import pytest
from hypothesis import settings

from demo import value


@pytest.mark.parametrize("n", [42], ids=["answer"])
def test_value(n):
    assert value() == n


def test_other(project_value):
    assert project_value == 42
    assert settings.default.max_examples == 1000
    assert settings.default.derandomize
    assert settings.default.database is None
    assert settings.default.deadline.total_seconds() == 0.2
""",
    )
    write_nested_property(project)
    assert git(GIT, "add", ".", directory=str(project)).returncode == 0
    assert (
        git(GIT, "commit", "-qm", "demo", directory=str(project)).returncode
        == 0
    )
    environment = FrozenOrderedDict.of({
        "XDG_CACHE_HOME": str(tmp_path / "cache")
    })
    begun = context(project, environment=environment, tools=SUBPROCESSES)
    assert (
        recording_run(
            begun,
            prefix=(executable, "-m", "pytest", "-q"),
            arguments=(
                "-p",
                RECORDER,
                "-p",
                "no:cacheprovider",
                "-p",
                "standards_hypothesis_runner",
                "--standards-hypothesis-profile=full",
            ),
            log=str(tmp_path / "test.log"),
        )
        == 0
    )
    candidates = (
        Candidate(
            key="value_1",
            scope=ScopeName("demo.py::value"),
            replaced="42",
            replacement="43",
        ),
    )
    found = recorded_coverage(begun, candidates)
    assert found is not None
    assert found.profile == "standards-full"
    assert found.collected == FrozenOrderedSet((
        "tests/nested/test_nested.py::test_nested",
        "tests/test_demo.py::test_other",
        "tests/test_demo.py::test_value[answer]",
    ))
    assert found.tests.get("value_1") == (
        "tests/test_demo.py::test_value[answer]",
    )

    write(project / "demo.py", text="def value():\n    return 43\n")
    assert (
        recorded_coverage(context(project, environment=environment), candidates)
        is None
    )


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
