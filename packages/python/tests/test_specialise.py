from ast import parse
from pathlib import Path

import pytest
from librarian import symbol_kinds
from std.collections import FrozenList

from standards_python.rules.specialise import findings


@pytest.mark.parametrize(
    ("binding", "lines"),
    FrozenList((
        ("held: Queue[Result[A, E]] = Queue(maxsize=1)", (5,)),
        ("held: asyncio.Queue[int] = Queue(maxsize=1)", (5,)),
        ("held: Queue[int] = asyncio.Queue(maxsize=1)", (5,)),
        ("held = Queue[Result[A, E]](maxsize=1)", ()),
        ("held: Queue[Result[A, E]] = queue_factory(maxsize=1)", ()),
        ("held: Queue = Queue(maxsize=1)", ()),
        ("class State:\n    held: Queue[Result[A, E]] = Queue(maxsize=1)", ()),
    )),
)
def test_type_arguments_belong_on_the_matching_class_call(
    binding: str,
    lines: tuple[int, ...],
) -> None:
    tree = parse(
        "import asyncio\n"
        "from asyncio import Queue\n"
        "from std.result import Result\n"
        "from os import environ as queue_factory\n"
        f"{binding}\n"
    )
    kinds = symbol_kinds(tree, file=Path("m.py"), root=Path())
    assert (
        FrozenList(item.line for item in findings(tree, kinds=kinds)) == lines
    )


def test_shadowed_class_name_does_not_specialise_the_call() -> None:
    tree = parse(
        "from asyncio import Queue\n"
        "def build(Queue):\n"
        "    held: Queue[int] = Queue()\n"
    )
    kinds = symbol_kinds(tree, file=Path("m.py"), root=Path())
    assert FrozenList(findings(tree, kinds=kinds)) == ()
