from pathlib import PurePosixPath
lazy from collections.abc import Iterator

import pytest
from checks.base.git_index import Entry
from standards_testkit.helpers import PINS, pinned
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_python.rules.commands import (
    IMPORTS,
    ImportEnvironment,
    conftests,
    import_linter,
    release_arguments,
)


def test_conftests_are_the_tracked_files_named_conftest() -> None:
    entries = (
        Entry(path=PurePosixPath("conftest.py"), mode="100644", blob="a"),
        Entry(path=PurePosixPath("tests/conftest.py"), mode="100644", blob="b"),
        Entry(
            path=PurePosixPath("tests/not_conftest.py"), mode="100644", blob="c"
        ),
        Entry(path=PurePosixPath("conftest.pyi"), mode="100644", blob="d"),
    )
    assert FrozenList(conftests(entries)) == (
        "conftest.py",
        "tests/conftest.py",
    )
    assert FrozenList(conftests(())) == ()


def interrupted_entries() -> Iterator[Entry]:
    yield Entry(
        path=PurePosixPath("app/conftest.py"), mode="100644", blob="fixture"
    )
    message = "entry scan interrupted"
    raise OSError(message)


def test_conftests_yields_before_reading_later_entries() -> None:
    paths = conftests(interrupted_entries())
    assert next(paths) == "app/conftest.py"
    with pytest.raises(OSError, match="entry scan interrupted"):
        _ = next(paths)


@pytest.mark.parametrize(
    ("texts", "profile_arguments"),
    FrozenList((
        ((), ()),
        (("settings.register_profile('full')\n",), ()),
        (("x = 1\n", 'settings.register_profile(\n    "full",\n)\n'), ()),
        (
            (
                "x = 1\n",
                'settings.register_profile(  "full", max_examples=9)\n',
            ),
            ("--hypothesis-profile=full",),
        ),
        (
            ('register_profile("fast")\nregister_profile("full")\n',),
            ("--hypothesis-profile=full",),
        ),
    )),
)
def test_release_tests_run_every_marker_and_the_full_profile_when_registered(
    texts: OrderedSequence[str],
    *,
    profile_arguments: OrderedSequence[str],
) -> None:
    assert release_arguments(texts) == ("-m", "", *profile_arguments)


def test_import_linter_runs_in_the_locked_environment() -> None:
    assert import_linter(PINS, environment=ImportEnvironment.LOCKED) == (
        "uv",
        "run",
        "--frozen",
        "-q",
        "python",
        "-c",
        IMPORTS,
        PINS.IMPORT_LINTER,
    )


def test_import_linter_without_a_lock_runs_the_pinned_tool() -> None:
    pins = pinned(FrozenOrderedDict.of({"IMPORT_LINTER": "2.5"}))
    assert import_linter(pins, environment=ImportEnvironment.ISOLATED) == (
        "uvx",
        "-q",
        "--from",
        "import-linter==2.5",
        "lint-imports",
    )
