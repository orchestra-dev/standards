from json import dumps
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base import values
from checks.base.mutation import Tally
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome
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
    judge_mutmut,
    module_results,
    mutant_names,
    mutant_patterns,
    mutmut_outcome,
    passing_modules,
    status_of,
)

KEY: Final = "app.core.x_f__mutmut_1"
RECORDED: Final = Path(__file__).parent / "mutmut"
TESTKIT: Final = "src/standards_testkit/recorded.py"
REPOSITORY_RULE: Final = "src/checks/rules/repository/gate_once.py"


def judged_mutmut(
    ran: MutmutRun, *, paths: Sequence[str], exceptions: Exceptions
) -> MutmutJudgement:
    return ok(judge_mutmut(ran, paths=paths, exceptions=exceptions))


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
    ran: MutmutRun, paths: Sequence[str], exceptions: Exceptions
) -> Outcome:
    return mutmut_outcome(
        judged_mutmut(ran, paths=paths, exceptions=exceptions)
    )


def meta(codes: Mapping[str, int | None]) -> str:
    return dumps(FrozenOrderedDict({"exit_code_by_key": codes}), default=dict)


def test_malformed_mutant_metadata_is_refused() -> None:
    path = "app/core.py"
    ran = mutmut_run("", FrozenOrderedDict({f"mutants/{path}.meta": "[]"}))
    found = judge_mutmut(ran, paths=(path,), exceptions=load(None))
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


def test_the_testkit_recording_module_scores_below_the_threshold() -> None:
    judged = judged_mutmut(
        recorded_run("recorded", TESTKIT),
        paths=(TESTKIT,),
        exceptions=load(None),
    )
    (score,) = judged.scores
    assert score.tally == Tally(killed=49, survived=13)
    assert len(score.missed) == 13
    assert not score.passes()
    outcome = mutmut_outcome(judged)
    assert outcome.status == 1
    first, *_ = lines(outcome)
    assert first == (
        f"{TESTKIT}: kill score 79% (49 of 62 counted mutants killed) is below 80%"
    )


def test_a_recorded_repository_rule_scores_above_the_threshold() -> None:
    ran = recorded_run("repository_rule", REPOSITORY_RULE)
    judged = judged_mutmut(ran, paths=(REPOSITORY_RULE,), exceptions=load(None))
    (score,) = judged.scores
    assert score.tally == Tally(killed=176, survived=7)
    outcome = mutmut_outcome(judged)
    assert outcome.status == 0
    first, *_ = lines(outcome)
    assert first == (
        f"{REPOSITORY_RULE}: kill score 96% (176 of 183 counted mutants killed) passes"
    )
    assert len(outcome.findings) == 7
    assert passing_modules(judged, modules=(REPOSITORY_RULE,)) == (
        REPOSITORY_RULE,
    )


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


def test_a_module_result_names_each_mutant_status_and_rewording() -> None:
    codes = FrozenOrderedDict({KEY: 0, "app.core.x_g__mutmut_1": 1})
    reworded_key = FrozenOrderedSet(("app.core.x_g__mutmut_1",))
    assert module_results(codes, reworded=reworded_key) == (
        MutmutResult(key=KEY, status="survived"),
        MutmutResult(
            key="app.core.x_g__mutmut_1", status="killed", reworded=True
        ),
    )


def test_a_dotted_directory_stays_in_the_mutant_name() -> None:
    name = "app.v2.core.x"
    assert mutant_names("src/app.v2/core.py") == (f"{name}_", f"{name}\u01c1")


def test_an_excepted_module_passes_and_still_lists_its_survivors() -> None:
    texts = FrozenOrderedDict({
        "exceptions.toml": entry("src/app/shell.py", rule="mutation")
    })
    keys = FrozenOrderedDict({
        "src/app/shell.py": "app.shell.x__mutmut_1",
        "src/app/core.py": "app.core.z__mutmut_3",
    })
    paths = FrozenList(keys)
    metadata = FrozenOrderedDict({
        f"mutants/{path}.meta": meta(FrozenOrderedDict({key: 0}))
        for path, key in keys.items()
    })
    judged = judged_mutmut(
        mutmut_run("", metadata), paths=paths, exceptions=excepted(texts)
    )
    assert passing_modules(judged, modules=paths) == ("src/app/shell.py",)
    outcome = mutmut_outcome(judged)
    assert lines(outcome) == (
        (
            "src/app/shell.py: kill score 0% (0 of 1 counted mutants killed)"
            " is below 80%; a mutation exception excuses it"
        ),
        (
            "src/app/core.py: kill score 0% (0 of 1 counted mutants killed) is below 80%"
        ),
        "app.shell.x__mutmut_1: survived",
        "app.core.z__mutmut_3: survived",
    )
    _, found = outcome.findings
    assert found == values.Finding(
        rule="mutation",
        message="app.core.z__mutmut_3: survived",
        path=PurePosixPath("src/app/core.py"),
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
    judged = judged_mutmut(ran, paths=(path,), exceptions=load(None))
    (score,) = judged.scores
    assert score.tally == Tally(killed=4)
    assert mutmut_outcome(judged).status == 0


def test_an_unchecked_mutant_fails_its_module() -> None:
    path = "src/app/core.py"
    codes = FrozenOrderedDict({
        f"app.core.x_f__mutmut_{n}": 1 for n in range(1, 10)
    }) | FrozenOrderedDict({KEY: None})
    metadata = FrozenOrderedDict({f"mutants/{path}.meta": meta(codes)})
    judged = judged_mutmut(
        mutmut_run("", metadata), paths=(path,), exceptions=load(None)
    )
    outcome = mutmut_outcome(judged)
    assert outcome.status == 1
    assert outcome.findings == (
        values.Finding(
            rule="mutation",
            message=f"{KEY}: not checked",
            path=PurePosixPath(path),
        ),
    )
    assert passing_modules(judged, modules=(path,)) == ()


def test_mutmut_findings_name_the_file_mutmut_mutated() -> None:
    path = "pkg/main.py"
    texts = FrozenOrderedDict({
        f"mutants/{path}.meta": meta(
            FrozenOrderedDict({"pkg.main.x__mutmut_1": 0})
        )
    })
    outcome = filter_mutmut(mutmut_run("", texts), (path,), load(None))
    assert outcome.findings == (
        values.Finding(
            rule="mutation",
            message="pkg.main.x__mutmut_1: survived",
            path=PurePosixPath(path),
        ),
    )


def test_an_exception_is_stale_once_its_module_reaches_the_score() -> None:
    path = "pkg/main.py"
    texts = FrozenOrderedDict({
        "exceptions.toml": (
            entry(path, rule="mutation")
            + entry("pkg/*.py", rule="mutation")
            + entry("pkg/skipped.py", rule="mutation")
        )
    })
    paths = (path, "pkg/skipped.py")

    def mutated(codes: Mapping[str, int | None]) -> Outcome:
        found = FrozenOrderedDict({
            **texts,
            f"mutants/{path}.meta": meta(codes),
        })
        return filter_mutmut(mutmut_run("", found), paths, excepted(found))

    assert mutated(FrozenOrderedDict({"pkg.main.x__mutmut_1": 0})).status == 0
    killed = FrozenOrderedDict({
        f"pkg.main.x__mutmut_{n}": 1 for n in range(1, 5)
    })
    stale = mutated(killed | FrozenOrderedDict({"pkg.main.x__mutmut_5": 0}))
    *_, line = stale.lines
    assert line.startswith(f"exceptions.toml ({path}, mutation):")
    assert stale.findings == (
        values.Finding(
            rule="mutation",
            message="pkg.main.x__mutmut_5: survived",
            path=PurePosixPath(path),
        ),
        values.Finding(
            rule="mutation", message=line, path=PurePosixPath("exceptions.toml")
        ),
    )
    assert (
        mutated(FrozenOrderedDict({"pkg.main.x__mutmut_1": None})).status == 0
    )


@pytest.mark.parametrize(
    ("module", "name"),
    FrozenList((
        ("src/app/core.py", "app.core.x"),
        ("app/core.py", "app.core.x"),
        ("src/app/__init__.py", "app.x"),
        ("tool.pyw", "tool.x"),
    )),
)
def test_a_modules_mutants_are_named_by_its_dotted_path(
    module: str, name: str
) -> None:
    assert mutant_names(module) == (f"{name}_", f"{name}\u01c1")
    assert mutant_patterns((module,)) == (f"{name}_*", f"{name}\u01c1*")


def test_a_file_mutmut_could_not_parse_reports_no_stale_entry() -> None:
    path = "pkg/main.py"
    texts = FrozenOrderedDict({
        "exceptions.toml": entry(path, rule="mutation"),
        f"mutants/{path}.meta": meta(
            FrozenOrderedDict({"pkg.main.x__mutmut_1": 1})
        ),
    })
    log = f"Unsupported syntax in {path} (match statement)"
    outcome = filter_mutmut(mutmut_run(log, texts), (path,), excepted(texts))
    assert outcome.status == 0
    assert all("exceptions.toml" not in line for line in outcome.lines)
