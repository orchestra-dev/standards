from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.values import Finding, Outcome
from checks.rules.repository.policy import Policy, paths
from standards_testkit.helpers import entry, lines, load, posix_paths
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from standards_python.languages.python import HOME, STANDARD_POLICY
from tests.policies import policy_run

STD: Final = "C:/standards"
PYTHON: Final = STANDARD_POLICY.configuration
NEEDS: Final = (
    "needs a path, a rule and a reason; fix: give it a non-empty `path`,"
    " `rule` and `reason`"
)
UNTRACKED: Final = (
    "path matches no tracked file; fix: point the path at a tracked file,"
    " or remove the entry"
)
STALE: Final = "matches no drift; fix: remove the entry"
UNKNOWN_PYTHON: Final = "unknown rule for python; fix: name a rule the python checks print, or remove the entry"


def test_paths_list_project_then_standard_files() -> None:
    files = ("src/a.py", "README.md", "tests/conftest.py")
    policy = Policy(
        configuration=PYTHON,
        standards=STD,
        files=posix_paths(files),
    )
    assert paths(policy, exceptions=load(None)) == (
        PurePosixPath("exceptions.toml"),
        PurePosixPath("pyproject.toml"),
        PurePosixPath("src/a.py"),
        PurePosixPath("tests/conftest.py"),
        PurePosixPath(HOME) / "config/pyproject.toml",
    )


def test_policy_passes_a_clean_project() -> None:
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("a.py",)),
        ),
        FrozenOrderedDict.of({"a.py": "x = 1\n"}),
    )
    assert outcome == Outcome(
        lines=FrozenList(("All checks passed",)),
        status=0,
    )


def test_policy_reports_problems_exceptions_suppressions_and_drift_in_order() -> (
    None
):
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/**", rule="E501")
        + entry("gone/**", rule="F401")
        + entry("src/a.py", rule="PUR001:x")
        + entry("pyproject.toml", rule="drift:tool.pytest.addopts:--b")
        + "[[exception]]\npath = 'x'\n",
        "pyproject.toml": "",
        "src/a.py": "x = 1  # noqa\n",
        f"{HOME}/config/pyproject.toml": '[tool.pytest]\naddopts = ["--a", "--b"]\n',
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a.py", "pyproject.toml")),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml: exception 5 {NEEDS}",
        f"exceptions.toml (gone/**, F401): {UNTRACKED}",
        (
            "src/a.py:1: `# noqa` silences ruff; fix: change the code so ruff"
            " passes, or, if the rule can't apply, an exception for that rule"
            " with its reason"
        ),
        (
            "pyproject.toml: tool.pytest.addopts lacks `--a`; fix: add `--a` to"
            " tool.pytest.addopts, or, if it can't apply, a"
            " `drift:tool.pytest.addopts:--a` exception with its reason"
        ),
        "Found 4 issues",
    )
    assert outcome.status == 1
    assert outcome.findings == (
        Finding(
            rule="drift:tool.pytest.addopts:--a",
            message=(
                "tool.pytest.addopts lacks `--a`; fix: add `--a` to"
                " tool.pytest.addopts, or, if it can't apply, a"
                " `drift:tool.pytest.addopts:--a` exception with its reason"
            ),
            path=PurePosixPath("pyproject.toml"),
        ),
    )


def test_policy_reports_a_comment_as_a_finding_at_its_line() -> None:
    texts = FrozenOrderedDict.of({
        "pyproject.toml": "",
        "src/a:b.py": "x = 1\ny = 2  # note\n",
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a:b.py",)),
        ),
        texts,
    )
    (line, _) = lines(outcome)
    assert line.startswith("src/a:b.py:2: comment; ")
    assert outcome.findings == (
        Finding(
            rule="comment",
            message=line.removeprefix("src/a:b.py:2: "),
            path=PurePosixPath("src/a:b.py"),
            line=2,
        ),
    )


def test_paths_name_the_definitions_of_excepted_rule_rules() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.py", rule="for-range-len")
        + entry("src/a.py", rule="STR001")
        + entry("src/a.py", rule="no-such-rule")
        + entry("src/b.py", rule="for-range-len"),
    })
    policy = Policy(
        configuration=PYTHON,
        standards=STD,
        files=posix_paths(("src/a.py",)),
    )
    exceptions = load(texts.get("exceptions.toml"))
    found = paths(policy, exceptions=exceptions)
    assert found[-4:] == (
        PurePosixPath(HOME) / "config/rules/rules/for-range-len.yml",
        PurePosixPath(HOME) / "config/rules-core/rules/for-range-len.yml",
        PurePosixPath(HOME) / "config/rules/rules/no-such-rule.yml",
        PurePosixPath(HOME) / "config/rules-core/rules/no-such-rule.yml",
    )


def test_policy_validates_core_rules_against_their_definitions() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.py", rule="core-no-raise")
        + entry("src/a.py", rule="core-no-such-rule"),
        "src/a.py": "x = 1\n",
        f"{HOME}/config/rules-core/rules/core-no-raise.yml": "id: core-no-raise\nrule:\n  kind: x\n",
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a.py",)),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml (src/a.py, core-no-such-rule): {UNKNOWN_PYTHON}",
        "Found 1 issues",
    )


@pytest.mark.parametrize(
    "rule_id",
    FrozenList(("for-range-len", "'for-range-len'", '"for-range-len"')),
)
def test_policy_validates_rule_and_structure_rules_against_their_definitions(
    rule_id: str,
) -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.py", rule="for-range-len")
        + entry("src/a.py", rule="no-such-rule")
        + entry("src/a.py", rule="STR001")
        + entry("src/a.py", rule="STR002:Class.method")
        + entry("src/a.py", rule="STR009"),
        "src/a.py": "x = 1\n",
        f"{HOME}/config/rules/rules/for-range-len.yml": f"id: {rule_id}\nseverity: warning\nrule:\n  kind: x\n",
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a.py",)),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml (src/a.py, no-such-rule): {UNKNOWN_PYTHON}",
        f"exceptions.toml (src/a.py, STR009): {UNKNOWN_PYTHON}",
        "Found 2 issues",
    )


def test_policy_validates_rule_and_structure_paths() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.py", rule="STR001")
        + entry("gone.py", rule="for-range-len")
        + entry("gone.py", rule="STR002"),
        "src/a.py": "x = 1\n",
        f"{HOME}/config/rules/rules/for-range-len.yml": "id: for-range-len\nrule:\n  kind: x\n",
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a.py",)),
        ),
        texts,
    )
    assert lines(outcome) == (
        f"exceptions.toml (gone.py, for-range-len): {UNTRACKED}",
        f"exceptions.toml (gone.py, STR002): {UNTRACKED}",
        "Found 2 issues",
    )


def test_a_drift_exception_that_covers_a_drift_is_not_stale() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry(
            "pyproject.toml",
            rule="drift:tool.pytest.addopts:--a",
        ),
        "pyproject.toml": "",
        f"{HOME}/config/pyproject.toml": '[tool.pytest]\naddopts = ["--a"]\n',
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("pyproject.toml",)),
        ),
        texts,
    )
    assert outcome == Outcome(
        lines=FrozenList(("All checks passed",)),
        status=0,
    )


def test_a_drift_exception_that_covers_no_drift_fails_as_stale() -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry(
            "pyproject.toml",
            rule="drift:tool.pytest.addopts:--a",
        ),
        "pyproject.toml": '[tool.pytest]\naddopts = ["--a"]\n',
        f"{HOME}/config/pyproject.toml": '[tool.pytest]\naddopts = ["--a"]\n',
    })
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("pyproject.toml",)),
        ),
        texts,
    )
    assert lines(outcome) == (
        (
            f"exceptions.toml (pyproject.toml, drift:tool.pytest.addopts:--a): {STALE}"
        ),
        "Found 1 issues",
    )


@pytest.mark.parametrize(
    "definition",
    FrozenList((
        "id: another-rule\n",
        'id: "another-rule"\n',
        "id: [for-range-len\n",
        "id: 1\n",
    )),
)
def test_policy_rejects_a_rule_definition_without_the_excepted_id(
    definition: str,
) -> None:
    texts = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.py", rule="for-range-len"),
        "src/a.py": "x = 1\n",
        f"{HOME}/config/rules/rules/for-range-len.yml": definition,
    })
    rejected = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a.py",)),
        ),
        texts,
    )
    assert lines(
        rejected,
    ) == (
        f"exceptions.toml (src/a.py, for-range-len): {UNKNOWN_PYTHON}",
        "Found 1 issues",
    )


def test_policy_rejects_malformed_reserved_python_keys() -> None:
    notes = FrozenOrderedDict.of({
        "exceptions.toml": entry("src/a.py", rule="STR001:")
        + entry("src/a.py", rule="bogus.rule")
        + entry("src/a.py", rule="E501")
        + entry("src/a.py", rule="simplify-boolean-expression"),
        "src/a.py": "x = 1\n",
    })
    accepted = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("src/a.py",)),
        ),
        notes,
    )
    assert lines(
        accepted,
    ) == (
        f"exceptions.toml (src/a.py, STR001:): {UNKNOWN_PYTHON}",
        f"exceptions.toml (src/a.py, bogus.rule): {UNKNOWN_PYTHON}",
        f"exceptions.toml (src/a.py, simplify-boolean-expression): {UNKNOWN_PYTHON}",
        "Found 3 issues",
    )


def test_a_comment_exception_covers_a_path_holding_a_colon() -> None:
    path = "src/odd:name.py"
    outcome = policy_run(
        Policy(configuration=PYTHON, standards=STD, files=posix_paths((path,))),
        FrozenOrderedDict.of({
            "exceptions.toml": entry(path, rule="comment"),
            path: "x = 1\n# note\n",
        }),
    )
    assert outcome == Outcome(
        lines=FrozenList(("All checks passed",)),
        status=0,
    )


def test_python_has_no_flaky_rule() -> None:
    python = policy_run(
        Policy(configuration=PYTHON, standards=STD, files=FrozenList()),
        FrozenOrderedDict.of({
            "exceptions.toml": entry("test_x", rule="flaky")
        }),
    )
    first_line, *_ = lines(python)
    assert first_line == f"exceptions.toml (test_x, flaky): {UNKNOWN_PYTHON}"


def drift_excepted(
    rule: str,
    texts: OrderedMapping[str, str],
) -> FrozenList[str]:
    excepted = FrozenOrderedDict.of({
        "exceptions.toml": entry("**", rule=rule),
        **texts,
    })
    files = FrozenList(path for path in texts if path != "exceptions.toml")
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(files),
        ),
        excepted,
    )
    return lines(
        outcome,
    )


@pytest.mark.parametrize("rule", FrozenList(("comment", "record-format")))
def test_clean_source_reports_its_stale_policy_exception(rule: str) -> None:
    outcome = policy_run(
        Policy(
            configuration=PYTHON,
            standards=STD,
            files=posix_paths(("a.py",)),
        ),
        FrozenOrderedDict.of({
            "exceptions.toml": entry("a.py", rule=rule),
            "a.py": "x = 1",
        }),
    )
    assert outcome.lines == (
        f"exceptions.toml (a.py, {rule}): matches no finding; fix: remove the entry",
        "Found 1 issues",
    )


def test_a_drift_exception_no_longer_allows_all() -> None:
    found = drift_excepted(
        "drift:__all__",
        FrozenOrderedDict.of({"src/extra.py": '__all__ = ("never_called",)\n'}),
    )
    assert found == (
        f"exceptions.toml (**, drift:__all__): {STALE}",
        (
            "src/extra.py: __all__ would keep its names out of unused; fix:"
            " remove __all__, or name a library's public items in an `unused`"
            " exception"
        ),
        "Found 2 issues",
    )


def test_a_drift_exception_no_longer_allows_an_import_alias() -> None:
    found = drift_excepted(
        "drift:import-alias",
        FrozenOrderedDict.of({"src/extra.py": "import json as json\n"}),
    )
    first, second, _ = found
    assert first == f"exceptions.toml (**, drift:import-alias): {STALE}"
    assert second.startswith("src/extra.py: `json as json` would keep")


def test_a_drift_exception_no_longer_allows_a_vulture_config() -> None:
    found = drift_excepted(
        "drift:tool.vulture",
        FrozenOrderedDict.of({
            "pyproject.toml": '[tool.vulture]\nignore_names = ["kept"]\n',
        }),
    )
    assert found == (
        f"exceptions.toml (**, drift:tool.vulture): {STALE}",
        (
            "pyproject.toml: tool.vulture would take code out of unused, and"
            " vulture never reads it; fix: remove tool.vulture, or name the"
            " items it kept in an `unused` exception"
        ),
        "Found 2 issues",
    )
