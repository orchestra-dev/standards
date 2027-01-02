from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.symbol_rules import run

CONVERSION: Final = "nested-frozen-collection-conversion"
PREFIX: Final = (
    "import std.collections as frozen\n"
    "from std.collections import FrozenList, FrozenOrderedSet as Unique\n"
)


@pytest.mark.parametrize(
    ("source", "locations"),
    FrozenList(
        ("FrozenList.of(Unique(xs))", ("app.py:3:1:",)),
        ("Unique.of(FrozenList.of(xs))", ("app.py:3:1:",)),
        ("FrozenList.of(FrozenList.of(xs))", ("app.py:3:1:",)),
        ("Unique.of(Unique.of(xs))", ("app.py:3:1:",)),
        (
            (
                "def collect(xs):\n    return frozen.FrozenList[str].of(\n"
                "        Unique[str].of(x for x in xs)\n    )"
            ),
            ("app.py:4:12:",),
        ),
        ("def f(Unique): return FrozenList.of(Unique(xs))", ()),
        ("FrozenList.of(other.FrozenOrderedSet(xs))", ()),
        ("FrozenList.of(sorted(Unique(xs)))", ()),
        ("FrozenList.of(render(x) for x in Unique(xs))", ()),
        ("FrozenList(Unique(xs))", ()),
        (
            "from std.consumers import duplicated\nif xs ^ duplicated(): reject()",
            (),
        ),
    ),
)
def test_diagnoses_the_outer_conversion(
    tmp_path: Path,
    source: str,
    locations: OrderedSequence[str],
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
            start
            for line in outcome.lines
            if f" {CONVERSION} " in line
            for start, _ in (line.split(maxsplit=1),)
        )
        == locations
    )


def test_exception_covers_a_vendor_api_that_indexes_its_input(
    tmp_path: Path,
) -> None:
    file = PurePosixPath("app.py")
    source = PREFIX + (
        "from difflib import SequenceMatcher\n"
        "def compare(paths):\n"
        "    return SequenceMatcher(a=FrozenList.of(Unique(paths))).get_opcodes()\n"
        "def collect(paths):\n"
        "    return FrozenList.of(Unique(paths))\n"
    )
    exceptions = load(
        f"""[[exception]]
path = "app.py"
rule = "{CONVERSION}"
names = ["compare"]
reason = "SequenceMatcher indexes the first-seen unique paths."
"""
    )
    outcome = run(
        tmp_path,
        sources=FrozenOrderedDict.of({file: source}),
        exceptions=exceptions,
        index=partial(indexed, root=tmp_path),
    )
    assert FrozenList.of(
        (finding.rule, finding.line) for finding in outcome.findings
    ) == (("nested-calls", 5), (CONVERSION, 7))
