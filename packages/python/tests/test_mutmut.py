from json import dumps
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base import values
from checks.base.mutation import Tally
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome
from checks.plan.declaration import Definition
from standards_testkit.helpers import entry, excepted, lines, load, ok
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.decode import decoded_json
from std.result import Err
lazy from checks.base.exceptions import Exceptions

from standards_python.languages.lexing import reworded, reworded_keys
from standards_python.rules.mutmut import (
    MutmutJudgement,
    MutmutMetadata,
    MutmutResult,
    MutmutRun,
    function_findings,
    function_results,
    judge_mutmut,
    mutant_patterns,
    mutant_prefix,
    mutmut_outcome,
    passing_functions,
    status_of,
)

KEY: Final = "app.core.x_f__mutmut_1"
RECORDED: Final = Path(__file__).parent / "mutmut"
TESTKIT: Final = "src/standards_testkit/recorded.py"
REPOSITORY_RULE: Final = "src/checks/rules/repository/gate_once.py"


def definition(path: str, name: str) -> Definition:
    return Definition(
        scope=f"{path}::{name}",
        path=path,
        name=FrozenList(name.split(".")),
        first=3,
        last=9,
    )


def judged_mutmut(
    ran: MutmutRun, *, definitions: Sequence[Definition], exceptions: Exceptions
) -> MutmutJudgement:
    return ok(judge_mutmut(ran, definitions=definitions, exceptions=exceptions))


def recorded_run(name: str, path: str) -> MutmutRun:
    return MutmutRun(
        log="",
        metadata=FrozenOrderedDict({
            f"mutants/{path}.meta": decoded_json(
                (RECORDED / f"{name}.meta.json").read_text(),
                schema=MutmutMetadata,
            )
        }),
        reworded=reworded_keys(
            ok(
                decoded_json(
                    (RECORDED / f"{name}.diffs.json").read_text(),
                    schema=Mapping[str, str],
                )
            )
        ),
    )


def recorded_diff(name: str, key: str) -> str:
    text = (RECORDED / f"{name}.diffs.json").read_text()
    return ok(decoded_json(text, schema=Mapping[str, str])).get(key, "")


def mutmut_run(
    log: str, texts: Mapping[str, str], diffs: Mapping[str, str] | None = None
) -> MutmutRun:
    return MutmutRun(
        log=log,
        metadata=FrozenOrderedDict(
            (path, decoded_json(text, schema=MutmutMetadata))
            for path, text in texts.items()
        ),
        reworded=FrozenOrderedSet(
            key
            for text in (diffs or EMPTY_MAPPING).values()
            for key in reworded_keys(
                ok(decoded_json(text, schema=Mapping[str, str]))
            )
        ),
    )


def filter_mutmut(
    ran: MutmutRun, definitions: Sequence[Definition], exceptions: Exceptions
) -> Outcome:
    return mutmut_outcome(
        judged_mutmut(ran, definitions=definitions, exceptions=exceptions)
    )


def meta(codes: Mapping[str, int | None]) -> str:
    return dumps(FrozenOrderedDict({"exit_code_by_key": codes}), default=dict)


def test_malformed_mutant_metadata_is_refused() -> None:
    path = "app/core.py"
    ran = mutmut_run("", FrozenOrderedDict({f"mutants/{path}.meta": "[]"}))
    found = judge_mutmut(
        ran, definitions=(definition(path, "f"),), exceptions=load(None)
    )
    assert isinstance(found, Err)
    assert found.error.message.startswith("Invalid JSON for MutmutMetadata")


@pytest.mark.parametrize(
    "key",
    FrozenList((
        "standards_testkit.recorded.x_basename__mutmut_4",
        "standards_testkit.recorded.x_recording_of__mutmut_10",
        "standards_testkit.recorded.x_untouched__mutmut_3",
        "standards_testkit.recorded.x_encoded__mutmut_2",
    )),
)
def test_a_mutant_that_only_changes_string_text_rewords(key: str) -> None:
    assert reworded(recorded_diff("recorded", key))


@pytest.mark.parametrize(
    "key",
    FrozenList((
        "standards_testkit.recorded.x_recording_of__mutmut_7",
        "standards_testkit.recorded.x_recording_of__mutmut_9",
        "standards_testkit.recorded.x_encoded__mutmut_1",
        "standards_testkit.recorded.x_encoded__mutmut_12",
    )),
)
def test_a_mutant_that_changes_code_does_not_reword(key: str) -> None:
    assert not reworded(recorded_diff("recorded", key))


def test_a_diff_without_changes_does_not_reword() -> None:
    assert not reworded("")


def test_a_diff_cut_inside_a_string_is_read_up_to_the_cut() -> None:
    diff = '--- a.py\n+++ a.py\n@@ -1,2 +1,2 @@\n-x = "a"\n+x = "b"\n """\n'
    assert reworded(diff)


def test_a_recorded_function_is_scored_on_its_own_mutants() -> None:
    encoded, untouched = (
        definition(TESTKIT, name) for name in ("encoded", "untouched")
    )
    judged = judged_mutmut(
        recorded_run("recorded", TESTKIT),
        definitions=(encoded, untouched),
        exceptions=load(None),
    )
    assert FrozenList(score.tally for score in judged.scores) == (
        Tally(killed=4, survived=6),
        Tally(killed=3),
    )
    outcome = mutmut_outcome(judged)
    assert outcome.status == 1
    first, second, *_ = lines(outcome)
    assert (first, second) == (
        (
            f"{TESTKIT}::encoded: kill score 40% (4 of 10 counted mutants"
            " killed) is below 80%"
        ),
        (
            f"{TESTKIT}::untouched: kill score 100% (3 of 3 counted mutants"
            " killed) passes"
        ),
    )
    assert passing_functions(judged) == (untouched.scope,)
    assert all(finding.line == encoded.first for finding in outcome.findings)
    assert len(outcome.findings) == 6


def test_a_passing_function_keeps_its_survivors_out_of_its_findings() -> None:
    allowed = definition(REPOSITORY_RULE, "allowed")
    judged = judged_mutmut(
        recorded_run("repository_rule", REPOSITORY_RULE),
        definitions=(allowed,),
        exceptions=load(None),
    )
    (score,) = judged.scores
    assert score.tally == Tally(killed=26, survived=2)
    outcome = mutmut_outcome(judged)
    assert outcome.status == 0
    assert len(lines(outcome)) == 3
    assert outcome.findings == ()
    assert function_findings(judged) == FrozenOrderedDict({
        allowed.scope: FrozenList()
    })


@pytest.mark.parametrize(
    "status",
    FrozenList(("not checked", "check was interrupted by user", "skipped")),
)
def test_an_unfinished_mutant_is_incomplete(status: str) -> None:
    assert MutmutResult(key=KEY, status=status).incomplete()


@pytest.mark.parametrize(
    "status", FrozenList(("survived", "no tests", "timeout"))
)
def test_a_finished_mutant_is_complete(status: str) -> None:
    assert not MutmutResult(key=KEY, status=status).incomplete()


@pytest.mark.parametrize(
    ("status", "fate"),
    FrozenList((
        ("killed", "killed"),
        ("timeout", "killed"),
        ("caught by type check", "killed"),
        ("survived", "survived"),
        ("suspicious", "survived"),
        ("no tests", "uncovered"),
        ("not checked", None),
    )),
)
def test_a_mutant_counts_by_its_status(status: str, fate: str | None) -> None:
    assert MutmutResult(key=KEY, status=status).fate() == fate
    assert MutmutResult(key=KEY, status=status, reworded=True).fate() is None


def test_a_mutant_reads_as_its_key_and_status() -> None:
    assert MutmutResult(key=KEY, status="survived").text() == f"{KEY}: survived"


@pytest.mark.parametrize(
    ("code", "status"),
    FrozenList((
        (0, "survived"),
        (1, "killed"),
        (3, "killed"),
        (None, "not checked"),
        (34, "skipped"),
        (-9, "segfault"),
        (99, "suspicious"),
    )),
)
def test_an_exit_code_names_its_status(code: int | None, status: str) -> None:
    assert status_of(code) == status


def test_a_function_result_names_each_of_its_mutants_and_rewording() -> None:
    codes = FrozenOrderedDict({
        KEY: 0,
        "app.core.x_g__mutmut_1": 1,
        "app.core.x_f_more__mutmut_1": 1,
    })
    reworded_key = FrozenOrderedSet((KEY,))
    assert function_results(
        codes,
        definition=definition("src/app/core.py", "f"),
        reworded=reworded_key,
    ) == (MutmutResult(key=KEY, status="survived", reworded=True),)


@pytest.mark.parametrize(
    ("path", "name", "prefix"),
    FrozenList((
        ("src/app/core.py", "f", "app.core.x_f__mutmut_"),
        ("app/core.py", "Box.put", "app.core.x\u01c1Box\u01c1put__mutmut_"),
        ("src/app/__init__.py", "f", "app.x_f__mutmut_"),
        ("src/app.v2/core.py", "f", "app.v2.core.x_f__mutmut_"),
        ("tool.pyw", "f", "tool.x_f__mutmut_"),
        ("src/app/core.py", "Outer.Inner.put", None),
    )),
)
def test_a_functions_mutants_are_named_by_its_module_and_qualname(
    path: str, name: str, prefix: str | None
) -> None:
    found = definition(path, name)
    assert mutant_prefix(found) == prefix
    assert mutant_patterns((found,)) == (
        (f"{prefix}*",) if prefix is not None else ()
    )


def test_an_excepted_function_passes_and_still_lists_its_survivors() -> None:
    texts = FrozenOrderedDict({
        "exceptions.toml": entry("src/app/shell.py", rule="mutation")
    })
    excused, failing = (
        definition("src/app/shell.py", "x"),
        definition("src/app/core.py", "z"),
    )
    metadata = FrozenOrderedDict({
        f"mutants/{found.path}.meta": meta(FrozenOrderedDict({key: 0}))
        for found, key in (
            (excused, "app.shell.x_x__mutmut_1"),
            (failing, "app.core.x_z__mutmut_3"),
        )
    })
    judged = judged_mutmut(
        mutmut_run("", metadata),
        definitions=(excused, failing),
        exceptions=excepted(texts),
    )
    assert passing_functions(judged) == (excused.scope,)
    outcome = mutmut_outcome(judged)
    assert lines(outcome) == (
        (
            "src/app/shell.py::x: kill score 0% (0 of 1 counted mutants"
            " killed) is below 80%; a mutation exception excuses it"
        ),
        (
            "src/app/core.py::z: kill score 0% (0 of 1 counted mutants"
            " killed) is below 80%"
        ),
        "app.shell.x_x__mutmut_1: survived",
        "app.core.x_z__mutmut_3: survived",
    )
    assert outcome.findings == (
        values.Finding(
            rule="mutation",
            message="app.core.x_z__mutmut_3: survived",
            path=PurePosixPath("src/app/core.py"),
            line=failing.first,
        ),
    )


def test_a_reworded_mutant_is_left_out_of_the_score() -> None:
    path = "src/app/core.py"
    *killed, reworded = (
        f"app.core.x_f__mutmut_{number}" for number in range(1, 6)
    )
    codes = FrozenOrderedDict((*((name, 1) for name in killed), (reworded, 0)))
    text = recorded_diff(
        "recorded", "standards_testkit.recorded.x_untouched__mutmut_3"
    )
    diffs = FrozenOrderedDict({
        f"mutants/{path}.diffs": dumps(
            FrozenOrderedDict({reworded: text}), default=dict
        )
    })
    ran = mutmut_run(
        "", FrozenOrderedDict({f"mutants/{path}.meta": meta(codes)}), diffs
    )
    judged = judged_mutmut(
        ran, definitions=(definition(path, "f"),), exceptions=load(None)
    )
    (score,) = judged.scores
    assert score.tally == Tally(killed=4)
    assert mutmut_outcome(judged).status == 0


def test_an_unchecked_mutant_fails_only_its_function() -> None:
    path = "src/app/core.py"
    codes = FrozenOrderedDict({
        f"app.core.x_f__mutmut_{n}": 1 for n in range(1, 10)
    }) | FrozenOrderedDict({"app.core.x_g__mutmut_1": None})
    metadata = FrozenOrderedDict({f"mutants/{path}.meta": meta(codes)})
    kept, unfinished = definition(path, "f"), definition(path, "g")
    judged = judged_mutmut(
        mutmut_run("", metadata),
        definitions=(kept, unfinished),
        exceptions=load(None),
    )
    outcome = mutmut_outcome(judged)
    assert outcome.status == 1
    assert outcome.findings == (
        values.Finding(
            rule="mutation",
            message="app.core.x_g__mutmut_1: not checked",
            path=PurePosixPath(path),
            line=unfinished.first,
        ),
    )
    assert passing_functions(judged) == (kept.scope,)


def test_a_function_without_mutants_passes() -> None:
    path = "src/app/core.py"
    metadata = FrozenOrderedDict({
        f"mutants/{path}.meta": meta(
            FrozenOrderedDict({"app.core.x_g__mutmut_1": 0})
        )
    })
    found = definition(path, "f")
    judged = judged_mutmut(
        mutmut_run("", metadata), definitions=(found,), exceptions=load(None)
    )
    assert passing_functions(judged) == (found.scope,)


def test_a_named_exception_is_stale_once_its_function_reaches_the_score() -> (
    None
):
    path = "pkg/main.py"
    texts = FrozenOrderedDict({
        "exceptions.toml": (
            entry(path, rule="mutation")
            + '[[exception]]\npath = "pkg/*.py"\nrule = "mutation"\n'
            + 'reason = "r"\nnames = ["main", "other"]\n'
        )
    })
    main = definition(path, "main")

    def mutated(codes: Mapping[str, int | None]) -> Outcome:
        found = FrozenOrderedDict({
            **texts,
            f"mutants/{path}.meta": meta(codes),
        })
        return filter_mutmut(mutmut_run("", found), (main,), excepted(found))

    assert (
        mutated(FrozenOrderedDict({"pkg.main.x_main__mutmut_1": 0})).status == 0
    )
    killed = FrozenOrderedDict({
        f"pkg.main.x_main__mutmut_{n}": 1 for n in range(1, 5)
    })
    stale = mutated(
        killed | FrozenOrderedDict({"pkg.main.x_main__mutmut_5": 0})
    )
    *_, line = stale.lines
    assert line.startswith("exceptions.toml (pkg/*.py, mutation):")
    assert "`main`" in line
    assert stale.status == 1
    assert stale.findings == (
        values.Finding(
            rule="mutation", message=line, path=PurePosixPath("exceptions.toml")
        ),
    )
    assert (
        mutated(FrozenOrderedDict({"pkg.main.x_main__mutmut_1": None})).status
        == 0
    )


def test_a_file_mutmut_could_not_parse_reports_no_stale_entry() -> None:
    path = "pkg/main.py"
    texts = FrozenOrderedDict({
        "exceptions.toml": (
            '[[exception]]\npath = "pkg/main.py"\nrule = "mutation"\n'
            'reason = "r"\nnames = ["main"]\n'
        ),
        f"mutants/{path}.meta": meta(
            FrozenOrderedDict({"pkg.main.x_main__mutmut_1": 1})
        ),
    })
    log = f"Unsupported syntax in {path} (match statement)"
    outcome = filter_mutmut(
        mutmut_run(log, texts), (definition(path, "main"),), excepted(texts)
    )
    assert outcome.status == 0
    assert all("exceptions.toml" not in line for line in outcome.lines)
