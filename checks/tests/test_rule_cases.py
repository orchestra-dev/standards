from pathlib import Path
from typing import Final

from standards_testkit.helpers import PINS
from standards_testkit.shells import context, faked, log, printed
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import repository, tracked, write
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.result import value

from checks.base.values import Failed, Passed, Reason, Skipped, Verdict
from checks.languages.rule_cases import cased, rule_cases
from checks.plan.declaration import (
    Finished,
    Invocation,
)
from checks.plan.verdicts import NOT_STARTED

RULES_CONFIG: Final = "ruleDirs:\n  - rules\ntestConfigs:\n  - testDir: tests\n"


def rule_tested(invocation: Invocation) -> Finished:
    _, *arguments = invocation.argv
    told = f"{' '.join(arguments)}\n".encode()
    return Finished(status=int("b/sgconfig.yml" in arguments), stdout=told)


def test_rule_cases_test_the_selected_rules_of_each_config(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "a/sgconfig.yml": RULES_CONFIG,
            "a/rules/x.y.yml": "",
            "a/rules/w.yml": "",
            "b/sgconfig.yml": RULES_CONFIG,
            "b/rules/z.yml": "",
        }),
    )
    tracked(root)
    given = context(root, tools=faked(rule_tested))
    [check] = rule_cases(given)
    assert check.tools == ("AST_GREP",)
    assert ran(check, given=given) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet("a/rules/w.yml", "a/rules/x.y.yml"),
    )
    _ = (given.logs / "rule-cases.log").unlink()
    chosen = ("a/rules/x.y.yml", "a/rules/w.yml", "b/rules/z.yml", "gone.yml")
    assert value(
        cased(given, selected=FrozenList.of(chosen)) > runtime.run
    ) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet.of(chosen[:2]),
    )
    pinned = f"-q --from ast-grep-cli=={PINS.AST_GREP} ast-grep test"
    tested = f"{pinned} --config {{}}/sgconfig.yml --skip-snapshot-tests"
    assert log(given, check="rule-cases").splitlines() == [
        f"{tested.format('a')} --filter ^(?:x\\.y|w)$",
        f"{tested.format('b')} --filter ^(?:z)$",
    ]
    assert value(
        cased(given, selected=FrozenList.of(chosen[:2])) > runtime.run
    ) == Verdict(status=Passed())
    unavailable = faked(printed(status=NOT_STARTED))
    missing = context(root, tools=unavailable)
    assert value(
        cased(missing, selected=FrozenList.of(chosen)) > runtime.run
    ) == Verdict(
        status=Skipped(
            reason=Reason(text="uvx not installed", fix="install uvx"),
        ),
    )


def guided_rule(name: str, *, guidance: str) -> str:
    return f"id: {name}\nlanguage: python\n{guidance}rule:\n  pattern: x\n"


def test_rule_cases_fail_each_rule_without_a_note_or_a_known_topic(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "a/sgconfig.yml": RULES_CONFIG,
            "a/rules/kept.yml": guided_rule(
                "kept",
                guidance="note: n\nmetadata:\n  topic: naming\n",
            ),
            "a/rules/bare.yml": guided_rule("bare", guidance=""),
            "a/rules/odd.yml": guided_rule(
                "odd",
                guidance="note: n\nmetadata:\n  topic: style\n",
            ),
            "a/rules/quiet.yml": guided_rule(
                "quiet",
                guidance="severity: hint\n",
            ),
        }),
    )
    tracked(root)
    silent = faked(printed())
    given = context(root, tools=silent)
    selected = (
        "a/rules/kept.yml",
        "a/rules/bare.yml",
        "a/rules/odd.yml",
        "a/rules/quiet.yml",
    )
    assert value(
        cased(given, selected=FrozenList.of(selected)) > runtime.run
    ) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet("a/rules/kept.yml", "a/rules/quiet.yml"),
    )
    assert log(given, check="rule-cases").splitlines()[-2:] == [
        (
            "a/rules/bare.yml: bare has no note and no topic; fix: give it a"
            " note and a topic"
        ),
        (
            "a/rules/odd.yml: odd has the topic style, which is not a topic;"
            " fix: give it one of the topics naming, immutability,"
            " control-flow, functions, types, errors, imports, layers,"
            " collections, text, tests, comments, modules"
        ),
    ]
