from pathlib import PurePosixPath
from typing import Final, NamedTuple
lazy from pathlib import Path

import pytest
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import STANDARDS, load_command_checks
from standards_testkit.shells import shell
from std.collections import FrozenList

from checks.cli import commanded
from checks.plan.parts import Part, Parts, load
from checks.runtime.schemas import decode_parts
from tests.test_language import KNOWN
lazy from checks.base.collections import ReadableSequence

LANGUAGES: Final = ("python", "rust", "typescript")
DECLARED: Final = """
[[part]]
language = "python"
path = "checks"

[[part]]
language = "python"
path = "."
checks = ["workflows", "doc-links"]
"""
COMMAND_CHECK: Final = """
[[check]]
name = "fixtures"
command = ["pytest"]
"""


def parts(text: str | None) -> Parts:
    loaded = load(
        decode_parts(text) if text is not None else None,
        languages=LANGUAGES,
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


class Invoked(NamedTuple):
    status: int
    out: str
    err: str


def invoke(
    folder: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
    *arguments: str,
) -> Invoked:
    status = commanded(shell(folder, known=KNOWN), given=arguments)
    captured = capsysbinary.readouterr()
    return Invoked(status, captured.out.decode(), captured.err.decode())


def test_run_and_verify_refuse_a_declaration_with_problems(
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    _ = (tmp_path / "checks.toml").write_text(
        '[[part]]\nlanguage = "go"\npath = "x"',
        encoding="utf-8",
    )
    for arguments in (("run",), ("verify",)):
        status, out, err = invoke(tmp_path, capsysbinary, *arguments)
        assert (status, out) == (2, "")
        assert "no known language" in err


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
    problems: ReadableSequence[str],
) -> None:
    assert FrozenList(parts(text).problems) == FrozenList(problems)


def test_load_declares_no_parts_from_malformed_toml() -> None:
    assert parts("[[part]").entries == FrozenList()


def test_run_names_a_part_that_is_not_declared(
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    _ = (tmp_path / "checks.toml").write_text(DECLARED, encoding="utf-8")
    status, out, err = invoke(tmp_path, capsysbinary, "run", "gone")
    assert (status, out) == (2, "")
    assert err == (
        "checks run: gone is no part of checks.toml; fix: name one of checks, .\n"
    )
