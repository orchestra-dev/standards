from json import dumps
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base import values
from checks.base.mutation import Tally
from checks.plan.declaration import Definition
from librarian.core.verification import ScopeName
from standards_testkit.helpers import lines, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err
lazy from std.collections import OrderedMapping

from standards_python.languages.mutation_fates import decoded_metadata
from standards_python.rules.mutmut import (
    FunctionScore,
    MutationChange,
    MutmutResult,
    MutmutRun,
    function_findings,
    function_results,
    judge_mutmut,
    mutant_patterns,
    mutant_prefix,
    mutation_candidates,
    mutmut_outcome,
    passing_functions,
    status_of,
)

KEY: Final = "app.core.x_f__mutmut_1"
RECORDED: Final = Path(__file__).parent / "mutmut"
TESTKIT: Final = PurePosixPath("src/standards_testkit/recorded.py")


def definition(path: PurePosixPath, name: str) -> Definition:
    return Definition(
        scope=ScopeName(f"{path}::{name}"),
        path=path,
        name=FrozenList.of(name.split(".")),
        first=3,
        last=9,
    )


def judged_mutmut(
    ran: MutmutRun,
    *,
    definitions: Iterable[Definition],
) -> FrozenList[FunctionScore]:
    return ok(judge_mutmut(ran, definitions=definitions))


def recorded_run(name: str, path: PurePosixPath) -> MutmutRun:
    return MutmutRun(
        metadata=FrozenOrderedDict.of({
            PurePosixPath(f"mutants/{path}.meta"): decoded_metadata(
                (RECORDED / f"{name}.meta.json").read_text(),
            ),
        }),
    )


def mutmut_run(texts: OrderedMapping[PurePosixPath, str]) -> MutmutRun:
    return MutmutRun(
        metadata=FrozenOrderedDict.of_pairs(
            (path, decoded_metadata(text)) for path, text in texts.items()
        ),
    )


def meta[Code: int | None](codes: OrderedMapping[str, Code]) -> str:
    return dumps(
        FrozenOrderedDict.of({"exit_code_by_key": codes}), default=dict
    )


def test_malformed_mutant_metadata_is_refused() -> None:
    path = PurePosixPath("app/core.py")
    ran = mutmut_run(
        FrozenOrderedDict.of({PurePosixPath(f"mutants/{path}.meta"): "[]"})
    )
    found = judge_mutmut(ran, definitions=(definition(path, "f"),))
    assert isinstance(found, Err)
    assert found.error.message == (
        "Invalid JSON for MutmutMetadataPayload: expected an object"
    )


def test_a_function_with_survivors_passes_with_its_counts_logged() -> None:
    encoded, untouched = (
        definition(TESTKIT, name) for name in ("encoded", "untouched")
    )
    judged = judged_mutmut(
        recorded_run("recorded", TESTKIT),
        definitions=(encoded, untouched),
    )
    assert FrozenList.of(score.tally for score in judged) == (
        Tally(killed=12, survived=6),
        Tally(killed=3, survived=1),
    )
    outcome = mutmut_outcome(judged)
    assert outcome.status == 0
    first, second, *survivors = lines(outcome)
    assert (first, second) == (
        f"{TESTKIT}::encoded: 12 killed, 6 survived, 0 untested",
        f"{TESTKIT}::untouched: 3 killed, 1 survived, 0 untested",
    )
    assert len(survivors) == 7
    assert FrozenList.of(passing_functions(judged)) == (
        encoded.scope,
        untouched.scope,
    )
    assert outcome.findings == ()
    assert FrozenOrderedDict.of_pairs(
        function_findings(judged)
    ) == FrozenOrderedDict.of({
        encoded.scope: FrozenList(),
        untouched.scope: FrozenList(),
    })


def test_an_untested_mutant_leaves_its_function_passing() -> None:
    path = PurePosixPath("src/app/core.py")
    codes = FrozenOrderedDict.of({
        "app.core.x_f__mutmut_1": 1,
        "app.core.x_f__mutmut_2": 0,
        "app.core.x_f__mutmut_3": 33,
    })
    found = definition(path, "f")
    run = mutmut_run(
        FrozenOrderedDict.of({
            PurePosixPath(f"mutants/{path}.meta"): meta(codes)
        })
    )
    judged = judged_mutmut(
        run,
        definitions=(found,),
    )
    [score] = judged
    assert score.tally == Tally(killed=1, survived=1, uncovered=1)
    assert mutmut_outcome(judged).status == 0
    assert FrozenList.of(passing_functions(judged)) == (found.scope,)


@pytest.mark.parametrize(
    "status",
    FrozenList(
        "not checked",
        "check was interrupted by user",
        "skipped",
        "timeout",
        "segfault",
        "suspicious",
    ),
)
def test_an_unfinished_mutant_is_incomplete(status: str) -> None:
    assert MutmutResult(key=KEY, status=status).incomplete()


@pytest.mark.parametrize(
    "status",
    FrozenList("survived", "no tests", "killed"),
)
def test_a_finished_mutant_is_complete(status: str) -> None:
    assert not MutmutResult(key=KEY, status=status).incomplete()


@pytest.mark.parametrize(
    ("status", "fate"),
    FrozenList(
        ("killed", "killed"),
        ("timeout", None),
        ("killed by types", "killed"),
        ("survived", "survived"),
        ("suspicious", None),
        ("no tests", "uncovered"),
        ("not checked", None),
    ),
)
def test_a_mutant_counts_by_its_status(status: str, fate: str | None) -> None:
    assert MutmutResult(key=KEY, status=status).fate() == fate


def test_a_mutant_reads_as_its_key_and_status() -> None:
    assert MutmutResult(key=KEY, status="survived").text() == f"{KEY}: survived"


@pytest.mark.parametrize(
    ("code", "status"),
    FrozenList(
        (0, "survived"),
        (1, "killed"),
        (3, "pytest error"),
        (None, "not checked"),
        (34, "skipped"),
        (37, "killed by types"),
        (-9, "segfault"),
        (99, "suspicious"),
    ),
)
def test_an_exit_code_names_its_status(code: int | None, status: str) -> None:
    assert status_of(code) == status


def test_a_function_result_names_each_of_its_mutants() -> None:
    codes = FrozenOrderedDict.of({
        KEY: 0,
        "app.core.x_g__mutmut_1": 1,
        "app.core.x_f_more__mutmut_1": 1,
    })
    defined = definition(PurePosixPath("src/app/core.py"), "f")
    assert FrozenList.of(
        function_results(
            codes,
            definition=defined,
        )
    ) == (MutmutResult(key=KEY, status="survived"),)


@pytest.mark.parametrize(
    ("path", "name", "prefix"),
    FrozenList(
        (PurePosixPath("src/app/core.py"), "f", "app.core.x_f__mutmut_"),
        (
            PurePosixPath("app/core.py"),
            "Box.put",
            "app.core.x\u01c1Box\u01c1put__mutmut_",
        ),
        (PurePosixPath("src/app/__init__.py"), "f", "app.x_f__mutmut_"),
        (PurePosixPath("src/app.v2/core.py"), "f", "app.v2.core.x_f__mutmut_"),
        (PurePosixPath("tool.pyw"), "f", "tool.x_f__mutmut_"),
        (PurePosixPath("src/app/core.py"), "Outer.Inner.put", None),
    ),
)
def test_a_functions_mutants_are_named_by_its_module_and_qualname(
    path: PurePosixPath,
    name: str,
    prefix: str | None,
) -> None:
    found = definition(path, name)
    assert mutant_prefix(found) == prefix
    assert mutant_patterns((found,)) == (
        (f"{prefix}*",) if prefix is not None else ()
    )


def test_an_unchecked_mutant_fails_only_its_function() -> None:
    path = PurePosixPath("src/app/core.py")
    codes = FrozenOrderedDict.of({
        f"app.core.x_f__mutmut_{n}": 1 for n in range(1, 10)
    }) | FrozenOrderedDict.of({"app.core.x_g__mutmut_1": None})
    metadata = FrozenOrderedDict.of({
        PurePosixPath(f"mutants/{path}.meta"): meta(codes)
    })
    kept, unfinished = definition(path, "f"), definition(path, "g")
    judged = judged_mutmut(mutmut_run(metadata), definitions=(kept, unfinished))
    outcome = mutmut_outcome(judged)
    assert outcome.status == 1
    assert outcome.findings == (
        values.Finding(
            rule="mutation",
            message="app.core.x_g__mutmut_1: not checked",
            path=path,
            line=unfinished.first,
        ),
    )
    assert FrozenList.of(passing_functions(judged)) == (kept.scope,)


def test_a_function_without_mutants_passes() -> None:
    path = PurePosixPath("src/app/core.py")
    metadata = FrozenOrderedDict.of({
        PurePosixPath(f"mutants/{path}.meta"): meta(
            FrozenOrderedDict.of({"app.core.x_g__mutmut_1": 0}),
        ),
    })
    found = definition(path, "f")
    judged = judged_mutmut(mutmut_run(metadata), definitions=(found,))
    assert FrozenList.of(passing_functions(judged)) == (found.scope,)


def test_match_arm_deletions_use_actual_replacement_and_source_order() -> None:
    path = PurePosixPath("src/app/core.py")
    first = "app.core.x_f__mutmut_9"
    last = "app.core.x_f__mutmut_2"
    left = "match value:\n    case 0: return 0\n"
    right = "match value:\n    case _: return 1\n"
    both = "match value:\n    case 0: return 0\n    case _: return 1\n"
    changes = FrozenOrderedDict[str, MutationChange](
        (last, MutationChange(before=both, after=left, line=12, column=4)),
        (first, MutationChange(before=both, after=right, line=4, column=4)),
    )
    found = mutation_candidates(definition(path, "f"), changes=changes)
    assert FrozenList.of(
        (each.key, each.replaced, each.replacement) for each in found
    ) == (
        (first, both, right),
        (last, both, left),
    )
