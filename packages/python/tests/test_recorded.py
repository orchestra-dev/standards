from standards_testkit.catalogued import Recorded
from standards_testkit.helpers import PINS
from standards_testkit.recordings import ast_grep, loaded, stale
from std.collections import FrozenList

from tests.cases import RECORDED
from tests.record.program import COMMAND, actionlint, ruff


def test_each_python_recording_names_the_pinned_tool_versions() -> None:
    versions = PINS
    assert (
        FrozenList.of(stale(RECORDED, versions=versions, command=COMMAND)) == ()
    )


def example(name: str) -> Recorded:
    [found] = loaded(RECORDED / f"{name}.json").outputs.values()
    return found


def test_ruff_keeps_the_cases_own_failure_and_projects_a_clean_pass() -> None:
    failing = example("unused-import")
    other = example("cast")
    together = Recorded(
        text=f"[{failing.text[1:-1]},{other.text[1:-1]}]", status=1
    )
    assert ruff((together,), "F401") == failing
    assert ruff((together,), "PLR0915") == example("20-statements")


def test_actionlint_uses_the_shellcheck_rule_code() -> None:
    line = '{"kind":"shellcheck","message":"SC2086: quote","filepath":"ci.yml","line":2,"column":3}\n'
    report = Recorded(text=line, status=1)
    assert actionlint((report,), "workflows/shellcheck/SC2086") == report
    assert actionlint((report,), "workflows/shellcheck/SC2046") == Recorded(
        text="", status=0
    )


def test_ast_grep_combines_only_hits_of_the_same_rule() -> None:
    unused = example("range-len")
    kept = example("clock-read")
    assert ast_grep((unused, kept), "clock-read") == kept
    assert ast_grep((unused, kept), "typeddict-in-shell") == Recorded(
        text="", status=0
    )
