lazy from collections.abc import Iterator

import pytest
from checks.base.git_index import Entry
from standards_testkit.helpers import PINS, pinned
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_python.rules.commands import (
    IMPORTS,
    conftests,
    import_linter,
    release_arguments,
)


def test_conftests_are_the_tracked_files_named_conftest() -> None:
    entries = (
        Entry(path="conftest.py", mode="100644", blob="a"),
        Entry(path="tests/conftest.py", mode="100644", blob="b"),
        Entry(path="tests/not_conftest.py", mode="100644", blob="c"),
        Entry(path="conftest.pyi", mode="100644", blob="d"),
    )
    assert FrozenList(conftests(entries)) == (
        "conftest.py",
        "tests/conftest.py",
    )
    assert FrozenList(conftests(())) == ()


def interrupted_entries() -> Iterator[Entry]:
    yield Entry(path="app/conftest.py", mode="100644", blob="fixture")
    message = "entry scan interrupted"
    raise OSError(message)


def test_conftests_yields_before_reading_later_entries() -> None:
    paths = conftests(interrupted_entries())
    assert next(paths) == "app/conftest.py"
    with pytest.raises(OSError, match="entry scan interrupted"):
        _ = next(paths)


@pytest.mark.parametrize(
    ("texts", "profiled"),
    FrozenList((
        ((), False),
        (("settings.register_profile('full')\n",), False),
        (("x = 1\n", 'settings.register_profile(\n    "full",\n)\n'), False),
        (
            (
                "x = 1\n",
                'settings.register_profile(  "full", max_examples=9)\n',
            ),
            True,
        ),
        (('register_profile("fast")\nregister_profile("full")\n',), True),
    )),
)
def test_release_tests_run_every_marker_and_the_full_profile_when_registered(
    texts: OrderedSequence[str],
    *,
    profiled: bool,
) -> None:
    full = ("--hypothesis-profile=full",) if profiled else ()
    assert release_arguments(texts) == ("-m", "", *full)


def test_import_linter_runs_in_the_locked_environment() -> None:
    assert import_linter(PINS, locked=True) == (
        "uv",
        "run",
        "--frozen",
        "-q",
        "python",
        "-c",
        IMPORTS,
    )


def test_import_linter_without_a_lock_runs_the_pinned_tool() -> None:
    pins = pinned(FrozenOrderedDict.of({"IMPORT_LINTER": "2.5"}))
    assert import_linter(pins, locked=False) == (
        "uvx",
        "-q",
        "--from",
        "import-linter==2.5",
        "lint-imports",
    )
