from json import dumps
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Mapping, Sequence

import pytest
from checks.base import values
from checks.base.mutation import Tally
from checks.base.schema import EMPTY_MAPPING
from checks.plan.declaration import Definition
from standards_testkit.helpers import lines, ok
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.decode import decoded_json
from std.result import Err

from standards_python.languages.lexing import reworded, reworded_keys
from standards_python.rules.mutmut import (
    FunctionScore,
    MutmutMetadata,
    MutmutResult,
    MutmutRun,
    SourceSpan,
    function_findings,
    function_results,
    judge_mutmut,
    mutant_patterns,
    mutant_prefix,
    mutation_candidates,
    mutmut_outcome,
    passing_functions,
    replacement_text,
    status_of,
)

KEY: Final = "app.core.x_f__mutmut_1"
RECORDED: Final = Path(__file__).parent / "mutmut"
TESTKIT: Final = "src/standards_testkit/recorded.py"


def definition(path: str, name: str) -> Definition:
    return Definition(
        scope=f"{path}::{name}",
        path=path,
        name=FrozenList(name.split(".")),
        first=3,
        last=9,
    )


def judged_mutmut(
    ran: MutmutRun,
    *,
    definitions: Sequence[Definition],
) -> FrozenList[FunctionScore]:
    return ok(judge_mutmut(ran, definitions=definitions))


def recorded_run(name: str, path: str) -> MutmutRun:
    return MutmutRun(
        metadata=FrozenOrderedDict({
            f"mutants/{path}.meta": decoded_json(
                (RECORDED / f"{name}.meta.json").read_text(),
                schema=MutmutMetadata,
            ),
        }),
        reworded=reworded_keys(
            ok(
                decoded_json(
                    (RECORDED / f"{name}.diffs.json").read_text(),
                    schema=Mapping[str, str],
                ),
            ),
        ),
    )


def recorded_diff(name: str, key: str) -> str:
    text = (RECORDED / f"{name}.diffs.json").read_text()
    return ok(decoded_json(text, schema=Mapping[str, str])).get(key, "")


def mutmut_run(
    texts: Mapping[str, str],
    diffs: Mapping[str, str] | None = None,
) -> MutmutRun:
    return MutmutRun(
        metadata=FrozenOrderedDict(
            (path, decoded_json(text, schema=MutmutMetadata))
            for path, text in texts.items()
        ),
        reworded=FrozenOrderedSet(
            key
            for text in (diffs or EMPTY_MAPPING).values()
            for key in reworded_keys(
                ok(decoded_json(text, schema=Mapping[str, str])),
            )
        ),
    )


def meta(codes: Mapping[str, int | None]) -> str:
    return dumps(FrozenOrderedDict({"exit_code_by_key": codes}), default=dict)


def test_malformed_mutant_metadata_is_refused() -> None:
    path = "app/core.py"
    ran = mutmut_run(FrozenOrderedDict({f"mutants/{path}.meta": "[]"}))
    found = judge_mutmut(ran, definitions=(definition(path, "f"),))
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


def test_a_function_with_survivors_passes_with_its_counts_logged() -> None:
    encoded, untouched = (
        definition(TESTKIT, name) for name in ("encoded", "untouched")
    )
    judged = judged_mutmut(
        recorded_run("recorded", TESTKIT),
        definitions=(encoded, untouched),
    )
    assert FrozenList(score.tally for score in judged) == (
        Tally(killed=4, survived=6),
        Tally(killed=3),
    )
    outcome = mutmut_outcome(judged)
    assert outcome.status == 0
    first, second, *survivors = lines(outcome)
    assert (first, second) == (
        f"{TESTKIT}::encoded: 4 killed, 6 survived, 0 untested",
        f"{TESTKIT}::untouched: 3 killed, 0 survived, 0 untested",
    )
    assert len(survivors) == 6
    assert passing_functions(judged) == (encoded.scope, untouched.scope)
    assert outcome.findings == ()
    assert function_findings(judged) == FrozenOrderedDict({
        encoded.scope: FrozenList(),
        untouched.scope: FrozenList(),
    })


def test_an_untested_mutant_leaves_its_function_passing() -> None:
    path = "src/app/core.py"
    codes = FrozenOrderedDict({
        "app.core.x_f__mutmut_1": 1,
        "app.core.x_f__mutmut_2": 0,
        "app.core.x_f__mutmut_3": 33,
    })
    found = definition(path, "f")
    judged = judged_mutmut(
        mutmut_run(FrozenOrderedDict({f"mutants/{path}.meta": meta(codes)})),
        definitions=(found,),
    )
    (score,) = judged
    assert score.tally == Tally(killed=1, survived=1, uncovered=1)
    assert mutmut_outcome(judged).status == 0
    assert passing_functions(judged) == (found.scope,)


@pytest.mark.parametrize(
    "status",
    FrozenList((
        "not checked",
        "check was interrupted by user",
        "skipped",
        "timeout",
        "segfault",
        "suspicious",
    )),
)
def test_an_unfinished_mutant_is_incomplete(status: str) -> None:
    assert MutmutResult(key=KEY, status=status).incomplete()


@pytest.mark.parametrize(
    "status",
    FrozenList(("survived", "no tests", "killed")),
)
def test_a_finished_mutant_is_complete(status: str) -> None:
    assert not MutmutResult(key=KEY, status=status).incomplete()


@pytest.mark.parametrize(
    ("status", "fate"),
    FrozenList((
        ("killed", "killed"),
        ("timeout", None),
        ("caught by type check", "killed"),
        ("survived", "survived"),
        ("suspicious", None),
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
        (3, "pytest error"),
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
    path: str,
    name: str,
    prefix: str | None,
) -> None:
    found = definition(path, name)
    assert mutant_prefix(found) == prefix
    assert mutant_patterns((found,)) == (
        (f"{prefix}*",) if prefix is not None else ()
    )


def test_a_reworded_mutant_is_left_out_of_the_score() -> None:
    path = "src/app/core.py"
    *killed, reworded = (
        f"app.core.x_f__mutmut_{number}" for number in range(1, 6)
    )
    codes = FrozenOrderedDict((*((name, 1) for name in killed), (reworded, 0)))
    text = recorded_diff(
        "recorded",
        "standards_testkit.recorded.x_untouched__mutmut_3",
    )
    diffs = FrozenOrderedDict({
        f"mutants/{path}.diffs": dumps(
            FrozenOrderedDict({reworded: text}),
            default=dict,
        ),
    })
    ran = mutmut_run(
        FrozenOrderedDict({f"mutants/{path}.meta": meta(codes)}),
        diffs,
    )
    judged = judged_mutmut(ran, definitions=(definition(path, "f"),))
    (score,) = judged
    assert score.tally == Tally(killed=4)
    assert mutmut_outcome(judged).status == 0


def test_an_unchecked_mutant_fails_only_its_function() -> None:
    path = "src/app/core.py"
    codes = FrozenOrderedDict({
        f"app.core.x_f__mutmut_{n}": 1 for n in range(1, 10)
    }) | FrozenOrderedDict({"app.core.x_g__mutmut_1": None})
    metadata = FrozenOrderedDict({f"mutants/{path}.meta": meta(codes)})
    kept, unfinished = definition(path, "f"), definition(path, "g")
    judged = judged_mutmut(mutmut_run(metadata), definitions=(kept, unfinished))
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
            FrozenOrderedDict({"app.core.x_g__mutmut_1": 0}),
        ),
    })
    found = definition(path, "f")
    judged = judged_mutmut(mutmut_run(metadata), definitions=(found,))
    assert passing_functions(judged) == (found.scope,)


def test_mutation_candidates_use_source_order_and_exact_changed_text() -> None:
    path = "src/app/core.py"
    first = "app.core.x_f__mutmut_9"
    second = "app.core.x_f__mutmut_2"
    metadata = MutmutMetadata(
        exit_code_by_key=FrozenOrderedDict(((second, None), (first, None))),
        source_span_by_key=FrozenOrderedDict((
            (second, SourceSpan(4, 15, 4, 16)),
            (first, SourceSpan(4, 11, 4, 12)),
        )),
    )
    found = mutation_candidates(
        definition(path, "f"),
        metadata=metadata,
        text="\n\ndef f():\n    return 1 + 1\n",
        diffs=FrozenOrderedDict((
            (
                second,
                "--- a\n+++ a\n@@ -1,2 +1,2 @@\n def f():\n-    return 1 + 1\n+    return 1 + 2",
            ),
            (
                first,
                "--- a\n+++ a\n@@ -1,2 +1,2 @@\n def f():\n-    return 1 + 1\n+    return 2 + 1",
            ),
        )),
    )
    assert FrozenList(
        (each.key, each.replaced, each.replacement) for each in found
    ) == (
        (first, "1", "2"),
        (second, "1", "2"),
    )


def test_replacement_preserves_the_unchanged_text_inside_the_source_span() -> (
    None
):
    diff = (
        "--- a\n+++ a\n@@ -1,2 +1,2 @@\n def f(value):\n"
        "-    return value + 1\n+    return value - 1"
    )
    assert replacement_text(diff, replaced="value + 1") == "value - 1"
