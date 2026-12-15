from collections.abc import Mapping
from functools import partial
from pathlib import Path, PurePosixPath
from sys import executable
from typing import Final

import pytest
from checks.base.values import Failed, Finding, Verdict
from checks.plan.units import PerRule, Units, nearest
from checks.runtime.process import run
from checks.runtime.units import (
    Checking,
    Growing,
    Observing,
    Opened,
    keyed,
    observed,
    opened,
)
from librarian.core.outcomes import Passed
from librarian.shell.interfaces.library import Keys
from standards_testkit.shells import committed
from standards_testkit.worktrees import tracked, write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages import units
from standards_python.languages.python import RECORDER

PYPROJECT: Final = (
    '[project]\nname = "sample"\n\n[tool.ruff]\nline-length = 80\n\n'
    '[tool.basedpyright]\ntypeCheckingMode = "strict"\n'
)
APP: Final = "def f():\n    return 1\n\n\ndef g():\n    return 2\n"
LIB: Final = "from app import f\n\n\ndef twice():\n    return f() * 2\n"
RULE: Final = "id: {name}\nlanguage: python\nrule:\n  pattern: print($A)\n"
TEST_A: Final = "import app\n\n\ndef test_f():\n    assert app.f() == 1\n"
TEST_B: Final = "import app\n\n\ndef test_g():\n    assert app.g() == 2\n"
TEST_C: Final = (
    "import pytest\n\nimport app\n\n\ndef test_one():\n"
    "    assert app.f() == 1\n\n\n@pytest.mark.parametrize('n', (1, 2))\n"
    "def test_many(n):\n    assert app.g() == 2\n"
)
SOURCES: Final[FrozenOrderedDict[str, str]] = FrozenOrderedDict((
    ("project/pyproject.toml", PYPROJECT),
    ("project/app.py", APP),
    ("project/lib.py", LIB),
    ("project/tests/test_a.py", TEST_A),
    ("project/tests/test_b.py", TEST_B),
    ("rules/one.yml", RULE.format(name="one")),
    ("rules/two.yml", RULE.format(name="two")),
))
APP_RULES: Final = ("rules one project/app.py", "rules two project/app.py")


def rules_at(root: Path) -> FrozenOrderedDict[str, PurePosixPath]:
    return FrozenOrderedDict(
        (name, PurePosixPath(root, "rules", f"{name}.yml"))
        for name in ("one", "two")
    )


def checking(name: str, *, given: Units) -> Checking:
    return Checking(
        check=f"python {name}",
        units=given,
        checkers=FrozenList(),
        version="1",
    )


def checkings(root: Path) -> FrozenList[Checking]:
    return FrozenList((
        checking("lint", given=units.LINT),
        checking("types", given=units.TYPES),
        checking("test", given=units.TESTS),
        checking("mutation", given=units.mutation(("app.py",))),
        checking(
            "rules",
            given=Units(
                grain=PerRule(rules=partial(rules_at, root)),
                tool="ast-grep",
            ),
        ),
    ))


def sources(path: str) -> bool:
    return path.endswith(".py") and not path.startswith("tests/")


def growing(library: Opened, *, root: Path) -> Growing:
    named = FrozenOrderedDict(
        (each.check.removeprefix("python "), each) for each in checkings(root)
    )
    return Growing(
        keys=library.keys,
        part=library.part,
        root=root.resolve(),
        otherwise=lambda _: sources,
        by=named.get,
    )


def keys_of(library: Opened, *, root: Path) -> FrozenOrderedDict[str, str]:
    found = keyed(checkings(root), growing=growing(library, root=root))
    assert not found.unknown
    return FrozenOrderedDict(
        (
            f"{check.removeprefix('python ')} {each.scope}",
            " ".join(each.keys.values()),
        )
        for check, grew in found.keyed.items()
        for each in grew
    )


def recorded(root: Path, *, selected: str = "tests") -> None:
    done = run(
        executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        RECORDER,
        selected,
        cwd=str(root / "project"),
    )
    assert done.returncode == 0, done.stdout


@pytest.fixture
def root(tmp_path: Path) -> Path:
    assert committed(tmp_path, files=SOURCES)
    recorded(tmp_path)
    return tmp_path


def changed(root: Path, *, edits: Mapping[str, str]) -> FrozenList[str]:
    first = opened(root / "project", root=root)
    assert isinstance(first, Opened)
    before = keys_of(first, root=root)
    write(root, files=edits)
    fresh = first.keys.refreshed()
    assert isinstance(fresh, Keys)
    after = keys_of(Opened(keys=fresh, part=first.part), root=root)
    assert after.keys() == before.keys()
    assert all(before.values())
    return FrozenList(
        sorted(name for name, key in before.items() if after.get(name) != key),
    )


def edited(path: str, *, old: str, new: str) -> FrozenOrderedDict[str, str]:
    text = SOURCES.get(path, "")
    assert old in text
    return FrozenOrderedDict(((path, text.replace(old, new)),))


def test_one_rule_edit_reruns_that_rule_over_every_file_and_no_other(
    root: Path,
) -> None:
    found = changed(
        root,
        edits=edited("rules/one.yml", old="print($A)", new="exec($A)"),
    )
    assert found == ("rules one project/app.py", "rules one project/lib.py")


def test_a_ruff_config_edit_reruns_the_ruff_units_and_no_other_tool(
    root: Path,
) -> None:
    found = changed(
        root,
        edits=edited("project/pyproject.toml", old="= 80", new="= 88"),
    )
    assert found == ("lint project",)


def test_a_body_edit_reruns_its_file_its_rules_its_cases_and_its_mutants(
    root: Path,
) -> None:
    found = changed(
        root,
        edits=edited("project/app.py", old="return 1", new="return 10"),
    )
    assert found == (
        "lint project",
        "mutation project/app.py::f",
        *APP_RULES,
        "test project/tests/test_a.py::test_f",
        "types project/app.py",
    )


def test_a_signature_edit_also_reruns_the_interface_units_of_importers(
    root: Path,
) -> None:
    found = changed(
        root,
        edits=edited("project/app.py", old="def f():", new="def f(x=1):"),
    )
    assert found == (
        "lint project",
        "mutation project/app.py::f",
        *APP_RULES,
        "test project/tests/test_a.py::test_f",
        "types project/app.py",
        "types project/lib.py",
    )


def test_a_test_edit_reruns_lint_and_its_mutants(root: Path) -> None:
    found = changed(
        root,
        edits=edited("project/tests/test_b.py", old="== 2", new=">= 2"),
    )
    assert found == (
        "lint project",
        "mutation project/app.py::g",
        "test project/tests/test_b.py::test_g",
    )


def test_a_finding_fails_only_its_rule_in_its_file(root: Path) -> None:
    library = opened(root / "project", root=root)
    assert isinstance(library, Opened)
    rules = checking(
        "rules",
        given=Units(grain=PerRule(rules=partial(rules_at, root))),
    )
    batch = keyed((rules,), growing=growing(library, root=root))
    grew = batch.keyed.get(rules.check, FrozenList())
    found = Finding(rule="one", message="", path=PurePosixPath("app.py"))
    outcomes = observed(
        Observing(
            grain=rules.units.grain,
            verdict=Verdict(status=Failed(), findings=FrozenList((found,))),
            ran=grew,
            after=grew,
        ),
        keys=library.keys,
        part=library.part,
        passing=False,
    )
    assert FrozenList(
        (each.scope, isinstance(outcome, Passed))
        for each, outcome in outcomes.items()
    ) == (
        ("one project/app.py", False),
        ("one project/lib.py", True),
        ("two project/app.py", True),
        ("two project/lib.py", True),
    )


def test_a_partial_recording_still_plans_every_test_of_the_file(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict((
        *SOURCES.items(),
        ("project/tests/test_c.py", TEST_C),
    ))
    assert committed(tmp_path, files=files)
    recorded(tmp_path, selected="tests/test_c.py::test_one")
    library = opened(tmp_path / "project", root=tmp_path)
    assert isinstance(library, Opened)
    found = keyed(
        (checking("test", given=units.TESTS),),
        growing=growing(library, root=tmp_path),
    )
    scopes = FrozenList(
        each.scope
        for grew in found.keyed.values()
        for each in grew
        if each.scope.startswith("project/tests/test_c.py")
    )
    assert scopes == (
        "project/tests/test_c.py::test_one",
        "project/tests/test_c.py::test_many",
    )


@pytest.mark.parametrize(
    "edits",
    FrozenList((
        FrozenOrderedDict((
            ("project/app.py", APP + "\nEXTRA = 1\n"),
            ("project/lib.py", LIB + "\nMORE = 2\n"),
        )),
        edited("rules/one.yml", old="print($A)", new="exec($A)"),
        edited("project/pyproject.toml", old="= 80", new="= 88"),
        FrozenOrderedDict((("project/app.py", "def broken(:\n"),)),
    )),
)
def test_cached_file_rule_keys_match_full_keying_after_edits(
    root: Path, edits: Mapping[str, str]
) -> None:
    cache = root / ".git" / "file-rule-keys"
    rules = checking(
        "rules",
        given=Units(
            grain=PerRule(rules=partial(rules_at, root)),
            config=FrozenList((nearest("pyproject.toml", "tool", "ruff"),)),
        ),
    )
    before = opened(root / "project", root=root)
    assert isinstance(before, Opened)
    first = growing(before, root=root)
    assert keyed((rules,), growing=first, rule_cache=cache) == keyed(
        (rules,), growing=first
    )
    assert cache.is_file()
    write(root, files=edits)
    after = opened(root / "project", root=root)
    assert isinstance(after, Opened)
    fresh = growing(after, root=root)
    expected = keyed((rules,), growing=fresh)
    assert keyed((rules,), growing=fresh, rule_cache=cache) == expected
    assert keyed((rules,), growing=fresh, rule_cache=cache) == expected


def test_a_renamed_file_uses_the_new_path_in_cached_rule_keys(
    root: Path,
) -> None:
    cache = root / ".git" / "file-rule-keys"
    rules = checking(
        "rules", given=Units(grain=PerRule(rules=partial(rules_at, root)))
    )
    before = opened(root / "project", root=root)
    assert isinstance(before, Opened)
    old = keyed((rules,), growing=growing(before, root=root), rule_cache=cache)
    _ = (root / "project/lib.py").rename(root / "project/renamed.py")
    tracked(root)
    after = opened(root / "project", root=root)
    assert isinstance(after, Opened)
    fresh = growing(after, root=root)
    result = keyed((rules,), growing=fresh, rule_cache=cache)
    assert result == keyed((rules,), growing=fresh)
    assert result != old
