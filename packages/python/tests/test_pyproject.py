from pathlib import PurePosixPath

from std.result import Err, Ok
from std.schema import Malformed

from standards_python.rules.pyproject import Pyproject, load_pyproject


def test_a_missing_pyproject_loads_the_defaults() -> None:
    assert load_pyproject(None) == Ok(Pyproject())


def test_a_malformed_pyproject_is_named_by_its_default_path() -> None:
    assert load_pyproject(Err(Malformed(message="bad"))) == Err(
        Malformed(message="pyproject.toml: bad"),
    )


def test_a_malformed_pyproject_is_named_by_its_given_path() -> None:
    assert load_pyproject(
        Err(Malformed(message="bad")),
        path=PurePosixPath("sub/pyproject.toml"),
    ) == Err(Malformed(message="sub/pyproject.toml: bad"))
