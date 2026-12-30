from pathlib import PurePosixPath
from typing import Final

import pytest
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import STANDARDS, load_command_checks
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from checks.plan.parts import Part, Parts, failures, load
from checks.runtime.schemas import decode_parts
from tests.part_data import DECLARED

LANGUAGES: Final = ("python", "rust", "typescript")
COMMAND_CHECK: Final = """
[[check]]
name = "fixtures"
command = ["pytest"]
"""


def parts(text: str | None) -> Parts:
    loaded = load(
        decode_parts(text) if text is not None else None,
        languages=FrozenList(LANGUAGES),
    )
    assert_lines_name_the_fix(loaded.problems)
    return loaded


def test_load_reads_parts_in_order() -> None:
    assert parts(DECLARED) == Parts(
        entries=FrozenList((
            Part(language="python", path=PurePosixPath("checks")),
            Part(
                language="python",
                path=PurePosixPath(),
                checks=FrozenList(("workflows", "doc-links")),
            ),
        )),
        problems=FrozenList(),
    )


def test_load_without_a_file_or_parts_declares_none() -> None:
    assert parts(None) == Parts(entries=FrozenList(), problems=FrozenList())
    assert parts(COMMAND_CHECK) == Parts(
        entries=FrozenList(),
        problems=FrozenList(),
    )


@pytest.mark.parametrize(
    ("text", "problem"),
    FrozenList((
        ('[[part]]\nlanguage = "go"\npath = "a"', "no known language"),
        ('[[part]]\nlanguage = "rust"', "no relative folder"),
        ('[[part]]\nlanguage = "rust"\npath = "/a"', "no relative folder"),
        ('[[part]]\nlanguage = "rust"\npath = "../a"', "no relative folder"),
        ('[[part]]\nlanguage = "rust"\npath = "a/"', "no relative folder"),
        ('[[part]]\nlanguage = "rust"\npath = "a"\nchecks = ["A"]', "checks"),
        ('[[part]]\nlanguage = "rust"\npath = "a"\nname = "x"', "unknown"),
        (
            (
                '[[part]]\nlanguage = "rust"\npath = "a"\n'
                '[[part]]\nlanguage = "python"\npath = "a"'
            ),
            "repeats the path `a`",
        ),
        ("[[part]", "correct the TOML"),
    )),
)
def test_load_names_each_problem(text: str, problem: str) -> None:
    (found,) = parts(text).problems
    assert problem in found


def test_a_part_with_problems_is_not_declared() -> None:
    loaded = parts(f'{DECLARED}\n[[part]]\nlanguage = "go"\npath = "x"')
    assert [part.path for part in loaded.entries] == [
        PurePosixPath("checks"),
        PurePosixPath(),
    ]


def test_command_checks_accept_the_part_table_beside_them() -> None:
    loaded = load_command_checks(
        f"{DECLARED}{COMMAND_CHECK}",
        language="python",
        packages=None,
    )
    assert not loaded.problems
    assert [command_check.name for command_check in loaded.entries] == [
        "fixtures",
    ]


def declared() -> Parts:
    text = (STANDARDS / "checks.toml").read_text(encoding="utf-8")
    loaded = parts(text)
    assert not loaded.problems
    return loaded


def test_each_declared_part_is_a_folder() -> None:
    assert all((STANDARDS / part.path).is_dir() for part in declared().entries)


FOLDER: Final = (
    "has no relative folder in `path`; fix: set `path` to the folder of the"
    ' part from the root, such as `path = "checks"`, or `"."` for the root'
)
LANGUAGE: Final = "has no known language; fix: set `language` to `python` or `rust` or `typescript`"
LIST: Final = (
    "must be a list of strings; fix: write it as a list of non-empty strings"
    " of lowercase letters, digits and -, such as"
)
BAD_LISTS: Final = '[[part]]\nlanguage = "rust"\npath = "a"\nchecks = ["A"]\n'
REPEATED: Final = (
    '[[part]]\nlanguage = "rust"\npath = "a"\n'
    '[[part]]\nlanguage = "rust"\npath = "b"\n'
    '[[part]]\nlanguage = "go"\npath = "a"'
)
TWO_BAD: Final = '[[part]]\nlanguage = "go"\npath = "a"\n[[part]]\nlanguage = "rust"\npath = "/b"'
REPEATS: Final = (
    "checks.toml: part 3 repeats the path `a`; fix: declare each folder once"
)
UNKNOWN: Final = (
    "checks.toml: part 1 has unknown keys: name; fix: remove them, keeping"
    " `language`, `path`, `checks`, `test-env`, `test-files`, `test-trees`"
)


@pytest.mark.parametrize(
    ("text", "problems"),
    FrozenList((
        (
            "[[part]]\npath = 'a\\b'\nlanguage = \"rust\"",
            FrozenList((f"checks.toml: part 1 {FOLDER}",)),
        ),
        (
            '[[part]]\nlanguage = "go"\npath = "a"',
            FrozenList((f"checks.toml: part 1 {LANGUAGE}",)),
        ),
        (
            BAD_LISTS,
            FrozenList((
                f'checks.toml: part 1 checks {LIST} `checks = ["doc-links"]`',
            )),
        ),
        (
            '[[part]]\nlanguage = "rust"\npath = "a"\nname = "x"',
            FrozenList((UNKNOWN,)),
        ),
        (REPEATED, FrozenList((f"checks.toml: part 3 {LANGUAGE}", REPEATS))),
        (
            TWO_BAD,
            FrozenList((
                f"checks.toml: part 1 {LANGUAGE}",
                f"checks.toml: part 2 {FOLDER}",
            )),
        ),
    )),
)
def test_load_words_each_problem_in_full(
    text: str,
    problems: OrderedSequence[str],
) -> None:
    assert FrozenList(parts(text).problems) == FrozenList(problems)


def test_load_declares_no_parts_from_malformed_toml() -> None:
    assert parts("[[part]").entries == FrozenList()


def test_part_reads_test_input_declarations() -> None:
    result = load(
        decode_parts("""\
[[part]]
language = "rust"
path = "."
test-env = ["MODE"]
test-files = ["ROM"]
test-trees = ["CACHE"]
"""),
        languages=FrozenList(("rust",)),
    )
    assert not result.problems
    (part,) = result.entries
    assert part.test_env == ("MODE",)
    assert part.test_file_variables == ("ROM",)
    assert part.test_trees == ("CACHE",)


@pytest.mark.parametrize(
    "key", FrozenList(("test-env", "test-files", "test-trees"))
)
@pytest.mark.parametrize("value", FrozenList(('"MODE"', '["BAD-NAME"]', "[0]")))
def test_part_rejects_invalid_test_input_names(key: str, value: str) -> None:
    result = load(
        decode_parts(
            f'[[part]]\nlanguage = "rust"\npath = "."\n{key} = {value}'
        ),
        languages=FrozenList(("rust",)),
    )
    assert not result.entries
    (problem,) = result.problems
    assert f"`{key}`" in problem


@pytest.mark.parametrize("status", FrozenList((1, 2)))
def test_verification_summarizes_only_the_parts_that_failed(
    status: int,
) -> None:
    statuses = FrozenOrderedDict.of({"core": 0, "client": status})
    assert failures("verify", statuses=statuses) == (
        "checks verify: failed in client",
    )
