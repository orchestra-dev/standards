from ast import parse

import pytest
from std.collections import FrozenList

from standards_python.rules.source import dotted, name_of


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("name", "name"),
        ("a.b.c", "a.b.c"),
        ("f().b", None),
        ("a[0].b", None),
    )),
)
def test_dotted_names_only_plain_attribute_chains(
    text: str,
    expected: str | None,
) -> None:
    assert dotted(parse(text, mode="eval").body) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    FrozenList((
        ("name", "name"),
        ("a.b", "b"),
        ("f.g()()", "g"),
        ("a[0]", None),
    )),
)
def test_name_of_names_the_called_or_last_attribute(
    text: str,
    expected: str | None,
) -> None:
    assert name_of(parse(text, mode="eval").body) == expected
