from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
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
    FrozenList((
        (DISCARDED, "[print(x) for x in xs]", (4,)),
        (DISCARDED, "{print(x) for x in xs}", (4,)),
        (DISCARDED, "{x: print(x) for x in xs}", (4,)),
        (DISCARDED, "(print(x) for x in xs)", (4,)),
        (DISCARDED, "names = [str(x) for x in xs]", ()),
        (DISCARDED, "FrozenList(f(x) for x in xs)", (4,)),
        (
            DISCARDED,
            "_ = frozen.FrozenOrderedDict(\n    entry(x) for x in xs\n)",
            (4,),
        ),
        (DISCARDED, "_ = Unique[object](work(x) for x in xs)", (4,)),
        (DISCARDED, "_: FrozenList[int] = FrozenList(f(x) for x in xs)", (4,)),
        (DISCARDED, "saved = FrozenList(f(x) for x in xs)", ()),
        (DISCARDED, "def build(xs): return FrozenList(f(x) for x in xs)", ()),
        (DISCARDED, "use(FrozenList(f(x) for x in xs))", ()),
        (DISCARDED, "_ = FrozenList(xs)", ()),
        (DISCARDED, "_ = FrozenList(x for x in xs)", ()),
        (DISCARDED, "_ = (f(x) for x in xs)", ()),
        (DISCARDED, "def f(FrozenList): FrozenList(g(x) for x in xs)", ()),
        (DISCARDED, "factory.FrozenList(f(x) for x in xs)", ()),
        (DISCARDED, "for x in xs: f(x)", ()),
        (FALLBACK, "advance(first, next(second, None))", (4,)),
        (FALLBACK, "next(first, FrozenList(x for x in xs))", (4,)),
        (FALLBACK, "next(first, Result(items=Unique(x for x in xs)))", (4,)),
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
            "def f(FrozenList): return next(first, FrozenList(x for x in xs))",
            (),
        ),
        (FALLBACK, "def f(advance): return next(first, advance(second))", ()),
    )),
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
        FrozenList(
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
        "    _ = FrozenList(print(x) for x in xs)\n"
        "def checked(xs):\n"
        "    FrozenList(print(x) for x in xs)\n"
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
    assert FrozenList(
        (finding.rule, finding.line) for finding in outcome.findings
    ) == ((DISCARDED, 8),)
