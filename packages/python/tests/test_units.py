from enum import Enum, auto
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.modules import module_name
from checks.base.values import Failed, Finding, Verdict
from checks.plan.declaration import Checker, Context
from checks.plan.units import Matching, PerCase, PerRule, Units, Wanted
from checks.runtime.units import (
    Checking,
    ExternalStandards,
    Growing,
    Observing,
    Opened,
    attributed,
    keyed,
    observed,
    opened,
)
from librarian.core import outcomes
from librarian.core.outcomes import Passed
from librarian.shell.interfaces.library import Keys
from standards_testkit.runner import Trace, controlled, record_calls
from standards_testkit.shells import committed, context, declared
from standards_testkit.worktrees import tracked, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import amend, to
from std.result import raised
from std.runtime import run

from standards_python.languages import units

PYPROJECT: Final = (
    '[project]\nname = "sample"\n\n[tool.ruff]\nline-length = 80\n\n'
    '[tool.basedpyright]\ntypeCheckingMode = "strict"\n\n[tool.pytest]\npythonpath = ["."]\n'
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
SOURCES: Final[FrozenOrderedDict[str, str]] = FrozenOrderedDict(
    ("project/pyproject.toml", PYPROJECT),
    ("fake-runner.txt", "controlled rule fixture"),
    ("project/app.py", APP),
    ("project/lib.py", LIB),
    ("project/tests/test_a.py", TEST_A),
    ("project/tests/test_b.py", TEST_B),
    ("rules/one.yml", RULE.format(name="one")),
    ("rules/two.yml", RULE.format(name="two")),
)
APP_RULES: Final = ("rules project/app.py",)


def rules_at(root: Path) -> OrderedMapping[str, PurePosixPath]:
    return FrozenOrderedDict.of_pairs(
        (name, PurePosixPath(root) / "rules" / f"{name}.yml")
        for name in ("one", "two")
    )


def checking(name: str, *, given: Units) -> Checking:
    return Checking(
        check=f"python {name}",
        units=given,
        checkers=FrozenList(),
        version="1",
        execution=controlled("fake-runner.txt")
        if isinstance(given.grain, PerRule)
        else None,
    )


def checkings(root: Path) -> FrozenList[Checking]:
    return FrozenList(
        checking("lint", given=units.LINT),
        checking("types", given=units.TYPES),
        checking("test", given=units.TESTS),
        checking("mutation", given=units.mutation((PurePosixPath("app.py"),))),
        checking(
            "rules",
            given=Units(
                grain=PerRule(rules=partial(rules_at, root)),
                tool="ast-grep",
            ),
        ),
    )


def sources(path: PurePosixPath) -> bool:
    return path.suffix == ".py" and not path.is_relative_to("tests")


def growing(library: Opened, *, root: Path) -> Growing:
    def select_sources(_checking: Checking) -> Wanted:
        return sources

    named = FrozenOrderedDict.of_pairs(
        (each.check.removeprefix("python "), each) for each in checkings(root)
    )
    return Growing(
        keys=library.keys,
        part=library.part,
        root=root.resolve(),
        otherwise=select_sources,
        by=named.get,
        enforced=FrozenOrderedSet(controlled("fake-runner.txt")),
    )


def keys_of(library: Opened, *, root: Path) -> OrderedMapping[str, str]:
    found = raised(
        keyed(checkings(root), growing=growing(library, root=root))
        > run(core_limit=1)
    )
    assert not found.unknown
    return FrozenOrderedDict.of_pairs(
        (
            f"{check.removeprefix('python ')} {each.scope}",
            str(each.fingerprint),
        )
        for check, grew in found.plan.checks.items()
        for each in grew
    )


def trace(root: Path, *, file: str, test: str, function: str) -> Trace:
    project = root / "project"
    return Trace(
        path=project / "tests" / file,
        test=test,
        source=project / "app.py",
        function=function,
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    assert committed(tmp_path, files=SOURCES)
    recording = record_calls(
        tmp_path,
        traces=(
            trace(tmp_path, file="test_a.py", test="test_f", function="f"),
            trace(tmp_path, file="test_b.py", test="test_g", function="g"),
        ),
    )
    raised(recording > run(core_limit=1))
    return tmp_path


def changed(root: Path, *, edits: OrderedMapping[str, str]) -> FrozenList[str]:
    first = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(first, Opened)
    before = keys_of(first, root=root)
    write(root, files=edits)
    fresh = raised(first.keys.refreshed() > run(core_limit=1))
    assert isinstance(fresh, Keys)
    after = keys_of(Opened(keys=fresh, part=first.part), root=root)
    assert after.keys() == before.keys()
    assert all(before.values())
    return FrozenList.of(
        sorted(name for name, key in before.items() if after.get(name) != key),
    )


def edited(
    path: PurePosixPath,
    *,
    old: str,
    new: str,
) -> FrozenOrderedDict[str, str]:
    name = path.as_posix()
    text = SOURCES.get(name, "")
    assert old in text
    return FrozenOrderedDict((name, text.replace(old, new)))


def test_a_new_root_document_keeps_test_and_mutation_keys(root: Path) -> None:
    first = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(first, Opened)
    before = FrozenOrderedDict.of_pairs(
        (name, key)
        for name, key in keys_of(first, root=root).items()
        if name.startswith(("test ", "mutation "))
    )
    assert FrozenList.of(sorted(before)) == (
        "mutation project/app.py::f",
        "mutation project/app.py::g",
        "test project/tests/test_a.py::test_f",
        "test project/tests/test_b.py::test_g",
    )
    assert all(before.values())

    assert committed(
        root, files=FrozenOrderedDict.of({"LANE-NOTES.md": "# Lane notes\n"})
    )
    fresh = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(fresh, Opened)
    after = FrozenOrderedDict.of_pairs(
        (name, key)
        for name, key in keys_of(fresh, root=root).items()
        if name.startswith(("test ", "mutation "))
    )
    assert after == before


def test_a_rule_edit_reruns_the_rules_over_every_file_and_no_other_check(
    root: Path,
) -> None:
    edits = edited(
        PurePosixPath("rules/one.yml"), old="print($A)", new="exec($A)"
    )
    found = changed(
        root,
        edits=edits,
    )
    assert found == ("rules project/app.py", "rules project/lib.py")


def test_a_ruff_config_edit_reruns_the_ruff_units_and_no_other_tool(
    root: Path,
) -> None:
    edits = edited(
        PurePosixPath("project/pyproject.toml"), old="= 80", new="= 88"
    )
    found = changed(
        root,
        edits=edits,
    )
    assert found == ("lint project",)


def format_lint_and_types(root: Path) -> OrderedMapping[str, str]:
    library = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(library, Opened)
    found = raised(
        keyed(
            (
                checking("format", given=units.FORMAT),
                checking("lint", given=units.LINT),
                checking("types", given=units.TYPES),
            ),
            growing=growing(library, root=root),
        )
        > run(core_limit=1)
    )
    assert not found.unknown
    return FrozenOrderedDict.of_pairs(
        (f"{check} {each.scope}", str(each.fingerprint))
        for check, units_for_check in found.plan.checks.items()
        for each in units_for_check
    )


@pytest.mark.parametrize("name", FrozenList("ruff.toml", ".ruff.toml"))
def test_adding_and_removing_a_ruff_config_only_rekeys_format_and_lint(
    root: Path,
    name: str,
) -> None:
    path = f"project/{name}"
    before = format_lint_and_types(root)
    write(root, files=FrozenOrderedDict((path, "line-length = 88\n")))
    tracked(root)
    after = format_lint_and_types(root)
    ruff = FrozenOrderedSet(
        "python format project/app.py",
        "python format project/lib.py",
        "python lint project",
    )
    assert before.keys() == after.keys()
    assert (
        FrozenOrderedSet.of(
            check for check, key in before.items() if after.get(check) != key
        )
        == ruff
    )
    (root / path).unlink()
    tracked(root)
    removed = format_lint_and_types(root)
    assert after.keys() == removed.keys()
    assert (
        FrozenOrderedSet.of(
            check for check, key in after.items() if removed.get(check) != key
        )
        == ruff
    )


def test_a_body_edit_reruns_its_file_its_rules_its_cases_and_its_mutants(
    root: Path,
) -> None:
    edits = edited(
        PurePosixPath("project/app.py"), old="return 1", new="return 10"
    )
    found = changed(
        root,
        edits=edits,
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
    edits = edited(
        PurePosixPath("project/app.py"), old="def f():", new="def f(x=1):"
    )
    found = changed(
        root,
        edits=edits,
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
    edits = edited(
        PurePosixPath("project/tests/test_b.py"), old="== 2", new=">= 2"
    )
    found = changed(
        root,
        edits=edits,
    )
    assert found == (
        "lint project",
        "mutation project/app.py::g",
        "test project/tests/test_b.py::test_g",
    )


def test_a_rule_finding_fails_only_its_file(root: Path) -> None:
    library = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(library, Opened)
    rules = checking(
        "rules",
        given=Units(grain=PerRule(rules=partial(rules_at, root))),
    )
    batch = raised(
        keyed((rules,), growing=growing(library, root=root)) > run(core_limit=1)
    )
    grew = batch.plan.checks.get(rules.check, FrozenList())
    found = Finding(
        rule="one", message="wrong call", line=2, path=PurePosixPath("app.py")
    )
    trial = Observing(
        grain=rules.units.grain,
        verdict=Verdict(status=Failed(), findings=FrozenList(found)),
        ran=grew,
    )
    charged = attributed(trial, keys=library.keys, part=library.part)
    decisions = observed(
        Observing(grain=trial.grain, verdict=charged, ran=grew),
        part=library.part,
    )
    (bad, *others) = decisions.items()
    scope, outcome = bad
    assert scope == "project/app.py"
    assert isinstance(outcome, outcomes.Failed)
    [diagnostic] = outcome.findings
    assert diagnostic.rule == "one"
    assert str(diagnostic.path) == "project/app.py"
    assert diagnostic.span is not None
    assert diagnostic.span.start.line == 2
    assert diagnostic.message == "wrong call"
    assert FrozenList.of(others) == (("project/lib.py", Passed()),)


@pytest.mark.parametrize(
    ("arguments", "expected"),
    FrozenList(
        (("tests/test_a.py",), ("tests/test_b.py",)),
        (("tests/test_b.py",), ("tests/test_a.py", "tests/test_b.py")),
        (
            ("tests/test_a.py", "-k", "other"),
            ("tests/test_a.py", "tests/test_b.py"),
        ),
        (("tests/test_a.py", "tests/test_b.py"), ("tests/test_b.py",)),
    ),
)
def test_only_a_full_command_for_an_ignored_module_owns_its_cases(
    tmp_path: Path,
    arguments: OrderedSequence[str],
    expected: OrderedSequence[str],
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "pyproject.toml": PYPROJECT
            + 'addopts = ["--ignore=tests/test_a.py"]\n',
        }),
    )
    command = FrozenList(*units.FULL_PYTEST, *arguments)
    given = amend(context(tmp_path), to(Context, commands=FrozenList(command)))
    grain = units.test_units(given).grain
    assert isinstance(grain, PerCase)
    assert isinstance(grain.files, Matching)
    assert (
        FrozenList.of(
            path
            for path in ("tests/test_a.py", "tests/test_b.py")
            if grain.files.wanted(PurePosixPath(path))
        )
        == expected
    )


def test_a_partial_recording_still_plans_every_test_of_the_file(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict(
        *SOURCES.items(), ("project/tests/test_c.py", TEST_C)
    )
    assert committed(tmp_path, files=files)
    one = trace(tmp_path, file="test_c.py", test="test_one", function="f")
    raised(record_calls(tmp_path, traces=(one,)) > run(core_limit=1))
    library = raised(
        opened(tmp_path / "project", root=tmp_path) > run(core_limit=1)
    )
    assert isinstance(library, Opened)
    found = raised(
        keyed(
            (checking("test", given=units.TESTS),),
            growing=growing(library, root=tmp_path),
        )
        > run(core_limit=1)
    )
    scopes = FrozenList.of(
        each.scope
        for grew in found.plan.checks.values()
        for each in grew
        if each.scope.startswith("project/tests/test_c.py")
    )
    assert scopes == (
        "project/tests/test_c.py::test_one",
        "project/tests/test_c.py::test_many",
    )


def test_renaming_a_file_changes_only_its_file_rule_keys(root: Path) -> None:
    original = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(original, Opened)
    before = keys_of(original, root=root)

    _ = (root / "project/lib.py").rename(root / "project/renamed.py")
    tracked(root)

    renamed = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(renamed, Opened)
    after = keys_of(renamed, root=root)

    moved = "rules project/lib.py"
    destination = "rules project/renamed.py"
    untouched = "rules project/app.py"
    assert moved in before
    assert destination in after
    assert before.get(moved) != after.get(destination)
    assert moved not in after
    assert untouched in before
    assert before.get(untouched) == after.get(untouched)


@pytest.mark.parametrize(
    ("path", "expected"),
    FrozenList(
        (PurePosixPath("checks/docs.py"), FrozenOrderedSet("doc-links")),
        (
            PurePosixPath("checks/ruff.py"),
            FrozenOrderedSet("python lint", "rules"),
        ),
        (
            PurePosixPath("checks/helper.py"),
            FrozenOrderedSet("doc-links", "python lint", "rules"),
        ),
    ),
)
def test_an_adapter_edit_changes_each_dependent_check_key(
    tmp_path: Path,
    path: PurePosixPath,
    expected: OrderedSet[str],
) -> None:
    adapters = FrozenOrderedDict[str, str](
        (
            "checks/docs.py",
            "from checks.helper import shared\n\ndef links():\n    return shared() + 1\n",
        ),
        (
            "checks/ruff.py",
            "from checks.helper import shared\n\ndef lint():\n    return shared() + 1\n",
        ),
        ("checks/helper.py", "def shared():\n    return 1\n"),
    )
    assert committed(tmp_path, files=SOURCES | adapters)
    first = raised(
        opened(tmp_path / "project", root=tmp_path) > run(core_limit=1)
    )
    assert isinstance(first, Opened)
    lint = FrozenList(
        Checker(module=module_name("checks.ruff"), qualname="lint")
    )
    declarations = (
        Checking(
            check="doc-links",
            units=Units(),
            checkers=FrozenList(
                Checker(module=module_name("checks.docs"), qualname="links")
            ),
            version="1",
        ),
        Checking(
            check="python lint",
            units=units.LINT,
            checkers=FrozenList(
                Checker(module=module_name("checks.ruff"), qualname="lint")
            ),
            version="ruff=1",
        ),
        Checking(
            check="external lint",
            units=units.LINT,
            checkers=FrozenList(
                Checker(module=module_name("checks.ruff"), qualname="lint")
            ),
            version="ruff=1 standards=2",
            standards_source=ExternalStandards(),
        ),
        Checking(
            check="rules",
            units=Units(
                grain=PerRule(rules=partial(rules_at, tmp_path)),
                tool="ast-grep",
            ),
            checkers=lint,
            version="ast-grep=1",
        ),
    )
    before = raised(
        keyed(declarations, growing=growing(first, root=tmp_path))
        > run(core_limit=1)
    )
    name = path.as_posix()
    original = adapters.get(name)
    assert original is not None
    write(
        tmp_path,
        files=FrozenOrderedDict((name, original.replace("1", "2"))),
    )
    refreshed = raised(first.keys.refreshed() > run(core_limit=1))
    assert isinstance(refreshed, Keys)
    after = raised(
        keyed(
            declarations,
            growing=growing(
                Opened(keys=refreshed, part=first.part), root=tmp_path
            ),
        )
        > run(core_limit=1)
    )
    for batch in (before, after):
        assert not batch.unknown
        for entries in batch.plan.checks.values():
            assert entries
            found = FrozenOrderedSet.of(each.fingerprint for each in entries)
            assert len(found) == len(entries)
    assert (
        FrozenOrderedSet.of(
            name
            for name, entries in before.plan.checks.items()
            if entries != after.plan.checks.get(name)
        )
        == expected
    )


def view_keys(root: Path) -> OrderedMapping[str, str]:
    project = root / "project"
    library = raised(opened(project, root=root) > run(core_limit=1))
    assert isinstance(library, Opened)
    rules = declared("python", check="rules", given=context(project)).units
    found = raised(
        keyed(
            (checking("rules", given=rules),),
            growing=growing(library, root=root),
        )
        > run(core_limit=1)
    )
    assert not found.unknown
    return FrozenOrderedDict.of_pairs(
        (str(each.scope), str(each.fingerprint))
        for batch in found.plan.checks.values()
        for each in batch
        if each.scope == "project/app.py"
    )


def test_a_local_framework_package_rekeys_the_hook_checks(
    tmp_path: Path,
) -> None:
    assert committed(tmp_path, files=SOURCES)
    before = view_keys(tmp_path)
    shadow = "project/src/PySide6/QtWidgets.py"
    write(
        tmp_path, files=FrozenOrderedDict.of({shadow: "class QWidget: pass\n"})
    )
    tracked(tmp_path)
    after = view_keys(tmp_path)
    assert before.keys() == after.keys()
    assert FrozenOrderedSet.of(
        name for name, key in before.items() if after.get(name) != key
    ) == FrozenOrderedSet("project/app.py")
    (tmp_path / shadow).unlink()
    tracked(tmp_path)
    assert view_keys(tmp_path) == before


class PytestDiscovery(Enum):
    COLLECTED = auto()
    SKIPPED = auto()


@pytest.mark.parametrize(
    ("path", "discovery"),
    FrozenList(
        (PurePosixPath("tests/test_a.py"), PytestDiscovery.COLLECTED),
        (PurePosixPath("test_a.py"), PytestDiscovery.COLLECTED),
        (PurePosixPath("tests/conftest.py"), PytestDiscovery.SKIPPED),
        (PurePosixPath("tests/helpers.py"), PytestDiscovery.SKIPPED),
        (PurePosixPath("tests/data/test_a.py"), PytestDiscovery.SKIPPED),
    ),
)
def test_the_test_units_are_the_test_files_pytest_collects(
    path: PurePosixPath,
    *,
    discovery: PytestDiscovery,
) -> None:
    assert units.collected_test(path) is (
        discovery is PytestDiscovery.COLLECTED
    )


def symbol_fingerprints(library: Opened, *, root: Path) -> FrozenList[str]:
    check = checking("symbol-rules", given=units.SYMBOL_RULES)
    batch = raised(
        keyed((check,), growing=growing(library, root=root)) > run(core_limit=1)
    )
    assert not batch.unknown
    [unit] = batch.plan.checks.get(check.check, FrozenList())
    return FrozenList(unit.fingerprint)


@pytest.mark.parametrize(
    ("path", "text"),
    FrozenList(
        (
            PurePosixPath("checks.toml"),
            '[[e2e]]\npath = "project/tests/test_a.py"\n',
        ),
        (
            PurePosixPath("project/pyproject.toml"),
            PYPROJECT
            + '[[tool.importlinter.contracts]]\ntype = "layers"\ncontainers = ["app"]\nlayers = ["shell", "core"]\n',
        ),
        (PurePosixPath("project/tests/helper.py"), "import app\n"),
    ),
)
def test_shell_inputs_invalidate_a_warm_symbol_result(
    root: Path,
    path: PurePosixPath,
    text: str,
) -> None:
    library = raised(opened(root / "project", root=root) > run(core_limit=1))
    assert isinstance(library, Opened)
    before = symbol_fingerprints(library, root=root)
    write(root, files=FrozenOrderedDict((path.as_posix(), text)))
    tracked(root)
    fresh = raised(library.keys.refreshed() > run(core_limit=1))
    assert isinstance(fresh, Keys)
    changed = symbol_fingerprints(
        Opened(keys=fresh, part=library.part), root=root
    )
    assert changed != before
    if path == PurePosixPath("project/pyproject.toml"):
        write(root, files=FrozenOrderedDict((path.as_posix(), PYPROJECT)))
    else:
        (root / path).unlink()
    tracked(root)
    restored = raised(fresh.refreshed() > run(core_limit=1))
    assert isinstance(restored, Keys)
    assert (
        symbol_fingerprints(Opened(keys=restored, part=library.part), root=root)
        == before
    )
