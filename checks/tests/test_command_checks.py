from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

import pytest
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import STANDARDS, load_command_checks, pinned
from std.collections import FrozenList, FrozenOrderedDict

from checks.plan.command_checks import (
    PART_E2E,
    CommandCheck,
    CommandChecks,
    NamedPackages,
    WholeProject,
    argv,
    line,
    nameable,
    units_of,
)
from checks.plan.units import PartScope, PerPart, Units

PACKAGES: Final = ("proto", "client", "app")
CONDUCTOR: Final = """
[[check]]
name = "ip-scrub"
command = ["tools/scrub.sh", "--check"]
paths = ["docs", "tools/scrub-ips.py"]

[[check]]
name = "wasm-clippy"
command = ["tools/wasm-clippy.sh"]
packages = ["proto", "app"]

[[check]]
name = "browser"
command = ["tools/e2e-browser.sh"]
"""


def load(
    text: str | None,
    language: str,
    packages: Iterable[str] | None,
) -> CommandChecks:
    loaded = load_command_checks(text, language=language, packages=packages)
    assert_lines_name_the_fix(loaded.problems)
    return loaded


def names(command_checks: Iterable[CommandCheck]) -> Iterator[str]:
    return (command_check.name for command_check in command_checks)


def test_load_parses_command_checks_in_order() -> None:
    loaded = load(CONDUCTOR, "rust", reversed(PACKAGES))
    assert loaded.problems == ()
    command_check, *_ = loaded.entries
    assert command_check == CommandCheck(
        name="ip-scrub",
        command=FrozenList(("tools/scrub.sh", "--check")),
        paths=FrozenList((
            PurePosixPath("docs"),
            PurePosixPath("tools/scrub-ips.py"),
        )),
    )
    _, command_check, *_ = loaded.entries
    assert command_check.packages == ("proto", "app")
    assert FrozenList(names(loaded.entries)) == (
        "ip-scrub",
        "wasm-clippy",
        "browser",
    )


def test_load_without_a_file_has_no_command_checks() -> None:
    loaded = load(None, "python", ())
    assert loaded.entries == ()
    assert loaded.problems == ()


def test_load_reports_invalid_toml() -> None:
    loaded = load("[[check]\n", "rust", ())
    (problem,) = loaded.problems
    assert problem.startswith("checks.toml: ")
    assert loaded.entries == ()


KEPT: Final = (
    "`name`, `command`, `tools`, `reads`, `paths`, `packages`, `cases`"
)
NO_NAME: Final = 'has no name of lowercase letters, digits and -; fix: set `name`, such as `name = "ip-scrub"`'
NO_COMMAND: Final = 'has no command; fix: set `command` to the list of arguments that runs the check, such as `command = ["tools/scrub", "--check"]`'
LINE_BREAK: Final = "command holds a line break or a tab; fix: write each argument on one line without tabs, or move it into a script"
CHECK: Final = '[[check]]\nname = "a"\n'
NO_PLACE: Final = "is no folder or file; fix: name a folder or a file by its relative path, without globs, such as `src`"


@pytest.mark.parametrize(
    ("text", "problem"),
    FrozenList((
        (
            "[other]\n",
            "unknown table `other`; fix: remove it, or make it a [[check]]",
        ),
        (
            f'{CHECK}command = ["b"]\nextra = 1\n',
            f"check 1 has unknown keys: extra; fix: remove them, keeping {KEPT}",
        ),
        (
            f'{CHECK}command = ["b"]\nreads = [""]\n',
            'check 1 reads must be a list of strings; fix: write it as a list of non-empty strings, such as `reads = ["shared"]`',
        ),
        *(
            (
                f'{CHECK}command = ["b"]\npaths = ["{text}"]\n',
                f"check 1 paths names `{text}`, which {NO_PLACE}",
            )
            for text in ("src/**", "docs/*.md", ".", "../web", "/src", "src/")
        ),
        ('[[check]]\nname = "A b"\ncommand = ["b"]\n', f"check 1 {NO_NAME}"),
        (f'{CHECK}command = "b --check"\n', f"check 1 {NO_COMMAND}"),
        (f"{CHECK}command = []\n", f"check 1 {NO_COMMAND}"),
        (f'{CHECK}command = ["b", ""]\n', f"check 1 {NO_COMMAND}"),
        (f'{CHECK}command = ["b", "c\\td"]\n', f"check 1 {LINE_BREAK}"),
        (f'{CHECK}command = ["b\\nc"]\n', f"check 1 {LINE_BREAK}"),
        (
            f'{CHECK}command = ["b"]\npackages = "proto"\n',
            'check 1 packages must be a list of strings; fix: write it as a list of non-empty strings, such as `packages = ["core"]`',
        ),
        (
            f'{CHECK}command = ["b"]\npackages = ["ghost"]\n',
            "check 1 names no workspace package `ghost`; fix: name a package of the workspace, or remove `ghost`",
        ),
        (
            f'{CHECK}command = ["b"]\ntools = "NODE"\n',
            'check 1 tools must be a list of strings; fix: write it as a list of non-empty strings, such as `tools = ["NODE"]`',
        ),
        (
            f'{CHECK}command = ["b"]\ntools = ["NODE", "GHOST"]\n',
            "check 1 names no pinned tool `GHOST`; fix: pin `GHOST` in its tool source, or remove it from `tools`",
        ),
    )),
)
def test_load_reports_each_problem(text: str, problem: str) -> None:
    loaded = load(text, "rust", PACKAGES)
    assert loaded.problems == (f"checks.toml: {problem}",)
    assert loaded.entries == ()


def test_an_e2e_table_belongs_in_the_root_checks_toml() -> None:
    suite = '[[e2e]]\npath = "tests/test_cli.py"\n'
    root = f'[[part]]\nlanguage = "rust"\npath = "."\n\n{suite}'
    assert load(suite, "rust", PACKAGES).problems == (PART_E2E,)
    assert load(root, "rust", PACKAGES).problems == ()


def test_packages_are_only_for_a_language_that_declares_them() -> None:
    text = f'{CHECK}command = ["b"]\npackages = ["proto"]\n'
    assert load(text, "python", None).problems == (
        "checks.toml: check 1 packages name workspace packages, which a python project has none of; fix: name the files in `paths` instead",
    )


def test_repeated_names_are_reported_and_the_first_kept() -> None:
    template = '[[check]]\nname = "a"\ncommand = ["{}"]\n'
    loaded = load(
        template.format("first") + template.format("second"),
        "rust",
        (),
    )
    assert loaded.problems == (
        "checks.toml: check 2 repeats the name `a`; fix: give each check its own name",
    )
    assert FrozenList(names(loaded.entries)) == ("a",)
    command_check, *_ = loaded.entries
    assert command_check.command == ("first",)


def test_every_problem_of_a_check_is_reported() -> None:
    text = (
        '[other]\n[[check]]\nname = "A"\ncommand = []\nwhy = 1\nhow = 2\n'
        '[[check]]\nname = "B"\ncommand = []\n'
        '[[check]]\nname = "a"\ncommand = ["b"]\npaths = "p"\n'
        'packages = ["ghost", "proto", "spirit"]\n'
    )
    assert load(text, "rust", PACKAGES).problems == (
        "checks.toml: unknown table `other`; fix: remove it, or make it a [[check]]",
        f"checks.toml: check 1 has unknown keys: how, why; fix: remove them, keeping {KEPT}",
        f"checks.toml: check 2 {NO_NAME}",
        f"checks.toml: check 2 {NO_COMMAND}",
        'checks.toml: check 3 paths must be a list of strings; fix: write it as a list of non-empty strings, such as `paths = ["src"]`',
        "checks.toml: check 3 names no workspace package `ghost`; fix: name a package of the workspace, or remove `ghost`",
        "checks.toml: check 3 names no workspace package `spirit`; fix: name a package of the workspace, or remove `spirit`",
    )


def test_a_repeated_name_is_found_among_all_earlier_command_checks() -> None:
    command_check = '[[check]]\nname = "{}"\ncommand = ["{}"]\n'
    text = (
        command_check.format("a", "b")
        + command_check.format("c", "d")
        + command_check.format("a", "")
    )
    assert load(text, "rust", ()).problems == (
        f"checks.toml: check 3 {NO_COMMAND}",
        "checks.toml: check 3 repeats the name `a`; fix: give each check its own name",
    )


def test_a_command_check_names_the_pinned_tools_it_runs() -> None:
    text = f'{CHECK}command = ["b"]\ntools = ["DX", "NODE"]\n'
    loaded = load(text, "rust", PACKAGES)
    assert loaded.problems == ()
    command_check, *_ = loaded.entries
    assert command_check.tools == ("DX", "NODE")
    conductor, *_ = load(CONDUCTOR, "rust", PACKAGES).entries
    assert conductor.tools == ()


PINNING: Final = """\
[[check]]
name = "a"
command = ["fetch", "--from", "dx==$DX", "$NODE$DX", "$1 $dx $OTHER", "a b"]
tools = ["DX", "NODE"]
"""


def test_a_command_takes_the_pins_its_arguments_name() -> None:
    loaded = load(PINNING, "rust", PACKAGES)
    assert loaded.problems == ()
    (command_check,) = loaded.entries
    pins = pinned(FrozenOrderedDict.of({"DX": "0.7.10", "NODE": "26.13.1"}))
    assert FrozenList(
        argv(
            command_check,
            pins=pins,
        )
    ) == (
        "fetch",
        "--from",
        "dx==0.7.10",
        "26.13.10.7.10",
        "$1 $dx $OTHER",
        "a b",
    )
    assert command_check.command[2:4] == ("dx==$DX", "$NODE$DX")


def test_a_command_is_keyed_as_the_line_a_shell_would_read() -> None:
    (command_check,) = load(PINNING, "rust", PACKAGES).entries
    assert (
        line(command_check)
        == "fetch --from 'dx==$DX' '$NODE$DX' '$1 $dx $OTHER' 'a b'"
    )
    scrub, *_ = load(CONDUCTOR, "rust", PACKAGES).entries
    assert line(scrub) == "tools/scrub.sh --check"


def test_packages_are_nameable_only_where_command_checks_name_them() -> None:
    assert nameable(("proto", "app"), scope=NamedPackages()) == (
        "proto",
        "app",
    )
    assert nameable(("proto", "app"), scope=WholeProject()) is None


NAMING: Final = """
[[check]]
name = "browser"
command = ["tools/e2e.sh"]
paths = ["web", "crates/app/web"]
reads = ["shared/schema.json"]

[[check]]
name = "scrub"
command = ["tools/scrub.py"]
paths = ["fixtures"]
"""


def test_a_command_check_reads_the_folders_and_files_it_names() -> None:
    browser, scrub = load(NAMING, "python", None).entries
    assert (units_of(browser).grain, units_of(scrub).grain) == (
        PerPart(
            scope=PartScope.WHOLE,
            paths=FrozenList((
                PurePosixPath("web"),
                PurePosixPath("crates/app/web"),
            )),
            reads=FrozenList((PurePosixPath("shared/schema.json"),)),
        ),
        PerPart(paths=FrozenList((PurePosixPath("fixtures"),))),
    )


def test_a_command_check_that_names_nothing_reads_its_whole_part() -> None:
    *_, browser = load(CONDUCTOR, "rust", PACKAGES).entries
    assert units_of(browser) == Units(tool=line(browser))


def test_fixture_commands_read_their_inputs_without_other_tests() -> None:
    fixtures = FrozenOrderedDict(
        (entry.name, entry.reads)
        for part in ("checks", "packages/typescript")
        for entry in load(
            (STANDARDS / part / "checks.toml").read_text(encoding="utf-8"),
            "python",
            None,
        ).entries
    )
    typescript = "typescript-fixtures"
    workflow = "workflow-fixtures"
    cases = (
        ("checks/tests/test_globs.py", ()),
        ("checks/tests/test_workflow_fixtures.py", (workflow,)),
        ("checks/src/checks/cli.py", (typescript, workflow)),
        (
            "packages/testkit/src/standards_testkit/end_to_end.py",
            (typescript, workflow),
        ),
        (
            "packages/python/src/standards_python/languages/hypothesis_plugin/standards_hypothesis_runner.py",
            (typescript, workflow),
        ),
        (
            "packages/typescript/tests/test_typescript_fixtures.py",
            (typescript,),
        ),
        (
            "packages/typescript/src/standards_typescript/config/fixtures/compliant/package.json",
            (typescript,),
        ),
        ("uv.lock", (typescript, workflow)),
    )
    for changed, expected in cases:
        found = FrozenList(
            name
            for name in (typescript, workflow)
            if any(
                PurePosixPath(changed).is_relative_to(path)
                for path in fixtures.get(name, ())
            )
        )
        assert found == expected, changed
