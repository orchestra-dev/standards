from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedMapping

from standards_python.languages.unused import (
    OUT_OF_REACH,
    Started,
    findings,
    sided,
)

CORE: Final = PurePosixPath("src/app/core.py")
NOTHING: Final = FrozenList[tuple[PurePosixPath, str]]()
TESTS: Final = PurePosixPath("tests/test_core.py")


def found(path: PurePosixPath, text: str) -> FrozenList[str] | None:
    sources = FrozenOrderedDict.of({path: text})
    side = "tests" if path == TESTS else "sources"
    result = findings(side, paths=FrozenList(path), sources=sources)
    return FrozenList.of(result) if result is not None else None


def test_a_private_variable_nothing_reads_is_unused() -> None:
    assert found(CORE, "_kept = 1\nprint(_kept)\n_hidden = 2\n") == (
        f"{CORE}:3: unused variable '_hidden' (60% confidence)",
    )


def test_a_private_argument_is_not_reported() -> None:
    assert found(CORE, "def run(_given):\n    return 1\n\n\nrun(1)\n") == ()


def test_a_test_function_is_unused_however_its_file_is_named() -> None:
    assert found(TESTS, "def test_one():\n    pass\n") == (
        f"{TESTS}:1: unused function 'test_one' (60% confidence)",
    )


def test_a_source_too_deep_to_walk_is_not_judged() -> None:
    assert found(CORE, "x = 1" + " + 1" * 100_000 + "\n") is None


def test_a_source_iterator_stops_after_the_requested_path() -> None:
    def paths() -> Iterator[PurePosixPath]:
        yield CORE
        raise AssertionError

    sources = sided(paths(), side="sources")
    assert next(sources) == CORE


def reported(
    files: OrderedMapping[str, str],
    *,
    spared: FrozenList[tuple[PurePosixPath, str]] = NOTHING,
) -> FrozenList[str]:
    sources = FrozenOrderedDict.of_pairs(
        (PurePosixPath(path), text) for path, text in files.items()
    )
    result = findings(
        "sources",
        paths=FrozenList.of(sources),
        sources=sources,
        started=Started(spared=spared),
    )
    return FrozenList.of(result or ())


def test_a_dead_group_is_reported_whole() -> None:
    text = "def top():\n    return inner()\n\n\ndef inner():\n    return 1\n"
    assert reported(FrozenOrderedDict.of({"src/app/core.py": text})) == (
        "src/app/core.py:1: unused function 'top' (60% confidence)",
        "src/app/core.py:5: unused function 'inner' (60% confidence)"
        + OUT_OF_REACH,
    )


def test_an_equal_name_in_another_module_hides_nothing() -> None:
    files = FrozenOrderedDict.of({
        "src/app/first.py": "def run():\n    return 1\n",
        "src/app/second.py": "def run():\n    return 2\n",
        "src/app/start.py": (
            "from app import second\nfrom app.second import run\n\n"
            "run()\nsecond.run()\n"
        ),
    })
    assert reported(files) == (
        "src/app/first.py:1: unused function 'run' (60% confidence)"
        + OUT_OF_REACH,
    )


def test_a_method_called_only_by_dead_code_is_reported() -> None:
    text = (
        "class Store:\n"
        "    def load(self):\n        return 1\n\n"
        "    def save(self):\n        return 2\n\n\n"
        "def dead(store):\n    return store.save()\n\n\n"
        "print(Store().load())\n"
    )
    assert reported(FrozenOrderedDict.of({"src/app/core.py": text})) == (
        "src/app/core.py:9: unused function 'dead' (60% confidence)",
        "src/app/core.py:5: unused method 'save' (60% confidence)"
        + OUT_OF_REACH,
    )


def test_what_an_excepted_name_calls_is_reached() -> None:
    text = "def top():\n    return inner()\n\n\ndef inner():\n    return 1\n"
    path = PurePosixPath("src/app/core.py")
    found = reported(
        FrozenOrderedDict.of({path.as_posix(): text}),
        spared=FrozenList((path, "top")),
    )
    assert found == (
        "src/app/core.py:1: unused function 'top' (60% confidence)",
    )


@pytest.mark.parametrize(
    "text",
    FrozenList(
        "def pytest_configure():\n    return helper()\n",
        "def build_wheel():\n    return helper()\n",
        "from .other import app\n\n\n@app.command\ndef started():\n    return helper()\n",
        "from external import Base\nclass Kept(Base):\n    def started(self):\n        return helper()\nKept()\n",
        "import app.core\n\napp.core.helper()\n",
        "from .core import *\n\nhelper()\n",
        "PLUGIN = 'app.core:helper'\nprint(PLUGIN.helper)\n",
    ),
)
def test_code_a_tool_starts_or_another_name_reaches_is_used(text: str) -> None:
    lead = "" if "core" in text else "from .core import helper\n"
    files = FrozenOrderedDict.of({
        "src/app/core.py": "def helper():\n    return 1\n",
        "src/app/other.py": "app = object()\nprint(app)\n",
        "src/app/start.py": lead + text,
    })
    assert not any("helper" in line for line in reported(files))
