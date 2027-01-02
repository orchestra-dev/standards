from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import load
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Finding
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.symbol_rules import run

PREFIX: Final = (
    "import std.collections as frozen\n"
    "from std.collections import FrozenList, FrozenOrderedSet as Unique\n"
    "from builtins import next as advance\n"
)
DISCARDED: Final = "comprehension-used-but-ignored-result"
FALLBACK: Final = "eager-next-default"


@pytest.mark.parametrize(
    ("rule", "source", "locations"),
    FrozenList(
        (DISCARDED, "[print(x) for x in xs]", (4,)),
        (DISCARDED, "{print(x) for x in xs}", (4,)),
        (DISCARDED, "{x: print(x) for x in xs}", (4,)),
        (DISCARDED, "(print(x) for x in xs)", (4,)),
        (DISCARDED, "names = [str(x) for x in xs]", ()),
        (DISCARDED, "FrozenList.of(f(x) for x in xs)", (4,)),
        (
            DISCARDED,
            "_ = frozen.FrozenOrderedDict.of_pairs(\n    entry(x) for x in xs\n)",
            (4,),
        ),
        (DISCARDED, "_ = Unique[object].of(work(x) for x in xs)", (4,)),
        (
            DISCARDED,
            "_: FrozenList[int] = FrozenList.of(f(x) for x in xs)",
            (4,),
        ),
        (DISCARDED, "saved = FrozenList.of(f(x) for x in xs)", ()),
        (
            DISCARDED,
            "def build(xs): return FrozenList.of(f(x) for x in xs)",
            (),
        ),
        (DISCARDED, "use(FrozenList.of(f(x) for x in xs))", ()),
        (DISCARDED, "_ = FrozenList.of(xs)", ()),
        (DISCARDED, "_ = FrozenList.of(x for x in xs)", ()),
        (DISCARDED, "_ = (f(x) for x in xs)", ()),
        (DISCARDED, "def f(FrozenList): FrozenList.of(g(x) for x in xs)", ()),
        (DISCARDED, "factory.FrozenList(f(x) for x in xs)", ()),
        (DISCARDED, "for x in xs: f(x)", ()),
        (FALLBACK, "advance(first, next(second, None))", (4,)),
        (FALLBACK, "next(first, FrozenList.of(x for x in xs))", (4,)),
        (FALLBACK, "next(first, Result(items=Unique.of(x for x in xs)))", (4,)),
        (FALLBACK, "next(first, sum(x for x in xs))", (4,)),
        (FALLBACK, "next(first, sum((x for x in xs), 1))", (4,)),
        (FALLBACK, "next(first, max((x for x in xs), key))", ()),
        (FALLBACK, "next(first, (x for x in next(second)))", (4,)),
        (FALLBACK, "next(first, lambda x=next(second): x)", (4,)),
        (FALLBACK, "next(first, (next(x) for x in xs))", ()),
        (FALLBACK, "next(first, (x for group in xs for x in next(group)))", ()),
        (FALLBACK, "next(first, lambda: next(second))", ()),
        (FALLBACK, "next(first, unrelated(x for x in xs))", ()),
        (FALLBACK, "next(first, FrozenList())", ()),
        (
            FALLBACK,
            (
                "def find(first, fallback):\n"
                "    match next(first, None):\n"
                "        case None:\n"
                "            return next(fallback, None)\n"
                "        case hit:\n"
                "            return hit\n"
                'assert find(iter((0,)), map(int, ("bad",))) == 0\n'
                "assert find(iter(()), iter((2,))) == 2"
            ),
            (),
        ),
        (FALLBACK, "next(first, False)", ()),
        (FALLBACK, "next(first, None)", ()),
        (FALLBACK, "default = next(second, None)\nnext(first, default)", ()),
        (FALLBACK, "def f(next): return next(first, next(second, None))", ()),
        (
            FALLBACK,
            "def f(FrozenList): return next(first, FrozenList.of(x for x in xs))",
            (),
        ),
        (FALLBACK, "def f(advance): return next(first, advance(second))", ()),
    ),
)
def test_resolved_collection_calls(
    tmp_path: Path,
    rule: str,
    source: str,
    locations: OrderedSequence[int],
) -> None:
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({
            PurePosixPath("app.py"): PREFIX + source
        }),
        exceptions=load(None),
        index=partial(indexed, root=tmp_path),
    )
    assert (
        FrozenList.of(
            finding.line for finding in outcome.findings if finding.rule == rule
        )
        == locations
    )


def test_one_named_exception_waives_both_discarded_comprehension_forms(
    tmp_path: Path,
) -> None:
    source = PREFIX + (
        "def waived(xs):\n"
        "    [print(x) for x in xs]\n"
        "    _ = FrozenList.of(print(x) for x in xs)\n"
        "def checked(xs):\n"
        "    FrozenList.of(print(x) for x in xs)\n"
    )
    exceptions = load(
        f"""[[exception]]
path = "app.py"
rule = "{DISCARDED}"
names = ["waived"]
reason = "The fixture intentionally demonstrates both forms."
"""
    )
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({PurePosixPath("app.py"): source}),
        exceptions=exceptions,
        index=partial(indexed, root=tmp_path),
    )
    assert FrozenList.of(
        (finding.rule, finding.line) for finding in outcome.findings
    ) == ((DISCARDED, 8),)


LIMIT: Final = "limit-duplicates"
REPEATS: Final = (
    "from std.consumers import duplicated as repeated\n"
    "from builtins import iter as values\n"
    "from builtins import next as first\n"
    "import std.consumers as group\n"
)
BOUNDED: Final = "def duplicated(*, at_most=None): ...\n"


def duplicate_uses(
    folder: Path,
    *,
    source: str,
    definition: str = BOUNDED,
    exceptions: str = "",
) -> OrderedSequence[Finding]:
    write(
        folder,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/consumers.py": definition,
        }),
    )
    outcome = run(
        folder,
        sources=FrozenOrderedDict.of({
            PurePosixPath("app.py"): REPEATS + source
        }),
        exceptions=load(exceptions),
        index=partial(indexed, root=folder),
    )
    return FrozenList.of(
        finding
        for finding in outcome.findings
        if finding.rule in {LIMIT, "nested-calls"}
    )


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "bad = next(iter(ids ^ repeated()), None)",
        "bad = first(values(ids ^ group.duplicated()))",
        "bad = (ids ^ repeated())[0]",
        "def check(ids): return bool(ids ^ repeated())",
        "def check(ids): return not ids ^ repeated()",
        "while ids ^ repeated(): break",
        "if ids ^ group.duplicated(): refuse()",
        "if ready and ids ^ repeated(): refuse()",
        "if not ids ^ group.duplicated(): go()",
        "assert ids ^ repeated()",
        "flag = 1 if ids ^ repeated() else 0",
        "if (None, None) ^ repeated(): refuse()",
        "if (key(row) for row in rows) ^ repeated(): refuse()",
    ),
)
def test_first_duplicate_uses_the_bound_in_the_resolved_api(
    tmp_path: Path,
    source: str,
) -> None:
    [found] = duplicate_uses(tmp_path, source=source)
    assert found.rule == LIMIT
    assert "at_most=1" in found.message
    assert "[None]" in found.message
    assert "unread" in found.message


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "if ids ^ repeated(at_most=None): go()",
        "if ids ^ repeated(at_most=2): go()",
        "if ids ^ repeated(*args): go()",
        "if ids ^ repeated(**options): go()",
        "if ids ^ other.duplicated(): go()",
        "if bad := ids ^ repeated(): report(', '.join(bad))",
        "def check(repeated): return bool(ids ^ repeated())",
        "def check(bool): return bool(ids ^ repeated())",
        "saved = (ids ^ repeated()) or defaults",
        "bad = (ids ^ repeated())[-1]",
        "bad = (ids ^ repeated())[False]",
        "bad = (ids ^ repeated())[0.0]",
        "bad = (ids ^ repeated())[1:]",
        "for name in ids ^ repeated(): report(name)",
        "match ids ^ repeated():\n    case [one]: only(one)",
    ),
)
def test_duplicate_limits_preserve_all_results_and_unresolved_calls(
    tmp_path: Path,
    source: str,
) -> None:
    assert not duplicate_uses(tmp_path, source=source)


def test_unavailable_limit_and_shadowed_consumers_keep_generic_chain(
    tmp_path: Path,
) -> None:
    expression = "show(next(iter(ids ^ repeated()), None))"
    for source, definition in (
        (expression, "def duplicated(): ..."),
        (expression, "def duplicated(**options): ..."),
        (expression, ""),
        (f"def read(next): return {expression}", BOUNDED),
        (f"def read(iter): return {expression}", BOUNDED),
        (f"def read(repeated): return {expression}", BOUNDED),
        (expression.replace("repeated()", "repeated(at_most=2)"), BOUNDED),
    ):
        [found] = duplicate_uses(tmp_path, source=source, definition=definition)
        assert found.rule == "nested-calls"


def test_duplicate_limits_keep_the_named_exception_local(
    tmp_path: Path,
) -> None:
    source = (
        "def required(ids): return next(iter(ids ^ repeated()), None)\n"
        "def other(ids): return bool(ids ^ repeated())\n"
    )
    exceptions = """[[exception]]
path = "app.py"
rule = "limit-duplicates"
names = ["required"]
reason = "The whole iterator must be consumed to validate its input."
"""
    [found] = duplicate_uses(tmp_path, source=source, exceptions=exceptions)
    assert (found.rule, found.line) == (LIMIT, 6)


def test_a_longer_chain_keeps_its_own_pipeline_guidance(tmp_path: Path) -> None:
    found = duplicate_uses(
        tmp_path, source="show(next(iter(ids ^ repeated()), None))"
    )
    assert FrozenList.of(issue.rule for issue in found) == (
        "nested-calls",
        LIMIT,
    )
