from typing import Final

from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.unused import findings

CORE: Final = "src/app/core.py"
TESTS: Final = "tests/test_core.py"


def found(path: str, text: str) -> FrozenList[str] | None:
    sources = FrozenOrderedDict.of({path: text})
    side = "tests" if path == TESTS else "sources"
    return findings(side, paths=(path,), sources=sources)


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
