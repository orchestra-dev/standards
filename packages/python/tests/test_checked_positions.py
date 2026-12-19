from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList

from standards_python.languages.sourced import indexed
from standards_python.rules.immutability import findings

CHECKED_POSITION: Final = """\
from std.collections import FrozenList


def sample_at(samples: FrozenList[int], position: int) -> int:
    if not 0 <= position < len(samples):
        raise ValueError("invalid sample position")
    return samples[position]
"""


@pytest.mark.parametrize(
    ("fragment", "reported"),
    FrozenList((
        ("return samples[position]", True),
        ("return samples[-1]", True),
        ("return samples[position : position + 1]", False),
        ("sample, = samples[position : position + 1]\n    return sample", True),
        (
            "a, *between, b = samples[position : end + 1]\n    return a, b",
            False,
        ),
        (
            "[sample] = samples[position : 1 + position]\n    return sample",
            True,
        ),
        ("sample, = samples[-2 : -2 + 1]\n    return sample", False),
        ("sample, = samples[position : other + 1]\n    return sample", False),
        (
            "sample, = samples[position : position + 1 : 2]\n    return sample",
            False,
        ),
    )),
)
def test_exact_singleton_unpack_is_reported(
    fragment: str, *, reported: bool
) -> None:
    assert (
        bool(judged(f"def read(samples, position):\n    {fragment}\n"))
        == reported
    )


def judged(source: str) -> FrozenList[str]:
    tree = parse(source)
    kinds = indexed(tree, PurePosixPath("probe.py"), root=Path.cwd())
    return FrozenList(found.message for found in findings(tree, kinds=kinds))


@pytest.mark.parametrize(
    "source",
    FrozenList((
        CHECKED_POSITION,
        CHECKED_POSITION
        .replace(
            "not 0 <= position < len(samples)",
            "position < 0 or position >= len(samples)",
        )
        .replace(
            'raise ValueError("invalid sample position")',
            "return Err(InvalidPosition(position=position))",
        )
        .replace(
            "    return samples[position]",
            "    sample = samples[position]\n    return Ok(sample)",
        ),
    )),
)
def test_adjacent_guard_allows_the_frozen_sequence_read(source: str) -> None:
    assert judged(source) == ()


def test_singleton_unpack_inside_container_implementation_is_allowed() -> None:
    assert (
        judged("""\
class One:
    def __getitem__(self, position):
        item, = self.samples[position : position + 1]
        return item
""")
        == ()
    )


@pytest.mark.parametrize(
    "source",
    FrozenList((
        CHECKED_POSITION.replace("FrozenList[int]", "tuple[int, str]"),
        CHECKED_POSITION.replace("FrozenList[int]", "list[int]"),
        CHECKED_POSITION.replace(
            "def sample_at(samples: FrozenList[int], position: int) -> int:",
            "samples: FrozenList[int] = FrozenList((1, 2))\ndef sample_at(position: int) -> int:",
        ),
        CHECKED_POSITION.replace("FrozenList[int]", "OrderedSequence[int]"),
        CHECKED_POSITION.replace(
            "    return samples[position]",
            "    if position == 1:\n        return samples[position]",
        ).replace("not 0 <= position < len(samples)", "position < 0"),
        CHECKED_POSITION.replace(
            "    return samples[position]", "    return samples[-1]"
        ),
        """\
from std.collections import FrozenList

def outer(samples: FrozenList[int], position: int):
    def inner():
        if position < 0 or position >= len(samples):
            return None
        return samples[position]
    return inner()
""",
        CHECKED_POSITION.replace("position: int", "position: object"),
        CHECKED_POSITION.replace("len(samples)", "len(other)"),
        CHECKED_POSITION.replace(
            'raise ValueError("invalid sample position")', "pass"
        ),
        CHECKED_POSITION.replace(
            "    return samples[position]",
            "    change()\n    return samples[position]",
        ),
        CHECKED_POSITION.replace(
            "    return samples[position]",
            "    position = -1\n    return samples[position]",
        ),
        CHECKED_POSITION.replace(
            "    return samples[position]",
            "    return consume(change(), samples[position])",
        ),
        (
            "def sample_at(samples, position, len):\n"
            "    if not 0 <= position < len(samples):\n"
            "        raise ValueError('invalid sample position')\n"
            "    return samples[position]\n"
        ),
    )),
)
def test_guard_proves_only_the_adjacent_read_on_a_frozen_sequence(
    source: str,
) -> None:
    assert any("raw element access" in message for message in judged(source))
