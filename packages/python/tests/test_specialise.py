from ast import parse
from functools import partial
from pathlib import Path, PurePosixPath

import pytest
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.catalog import SPECIALISE_THE_CALL
from standards_python.rules.specialise import findings
from standards_python.rules.symbol_rules import run


@pytest.mark.parametrize(
    ("binding", "lines"),
    FrozenList(
        ("held: Queue[Result[A, E]] = Queue(maxsize=1)", (5,)),
        ("held: asyncio.Queue[int] = Queue(maxsize=1)", (5,)),
        ("held: Queue[int] = asyncio.Queue(maxsize=1)", (5,)),
        ("held = Queue[Result[A, E]](maxsize=1)", ()),
        ("held: Queue[Result[A, E]] = queue_factory(maxsize=1)", ()),
        ("held: Queue = Queue(maxsize=1)", ()),
        ("class State:\n    held: Queue[Result[A, E]] = Queue(maxsize=1)", ()),
    ),
)
def test_type_arguments_belong_on_the_matching_class_call(
    binding: str,
    lines: OrderedSequence[int],
) -> None:
    text = (
        "import asyncio\n"
        "from asyncio import Queue\n"
        "from std.result import Result\n"
        "from os import environ as queue_factory\n"
        f"{binding}\n"
    )
    tree = parse(text)
    kinds = symbol_kinds(tree, file=Path("m.py"), root=Path())
    assert (
        FrozenList.of(item.line for item in findings(tree, kinds=kinds))
        == lines
    )


def test_shadowed_class_name_does_not_specialise_the_call() -> None:
    text = (
        "from asyncio import Queue\n"
        "def build(Queue):\n"
        "    held: Queue[int] = Queue()\n"
    )
    tree = parse(text)
    kinds = symbol_kinds(tree, file=Path("m.py"), root=Path())
    assert FrozenList.of(findings(tree, kinds=kinds)) == ()


def test_the_named_rule_exception_covers_specialising_a_call() -> None:
    sources = FrozenOrderedDict.of({
        PurePosixPath(
            "m.py"
        ): "from asyncio import Queue\nheld: Queue[int] = Queue()\n",
    })
    root = Path.cwd()
    index = partial(indexed, root=root)
    found = run(root, sources=sources, exceptions=load(None), index=index)
    [finding] = found.findings
    assert finding.rule == SPECIALISE_THE_CALL
    exceptions = load(entry("m.py", rule=SPECIALISE_THE_CALL))
    waived = run(
        root,
        sources=sources,
        exceptions=exceptions,
        index=index,
    )
    assert waived.status == 0
