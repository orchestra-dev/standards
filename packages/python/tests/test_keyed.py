from pathlib import PurePosixPath
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.keyed import KeyedField, keyed

RECORD: Final = """\
import typing
from typing import Final, TypedDict


class Record(TypedDict):
    read: str
    unread: int


class Other(typing.TypedDict):
    named: str


class Plain:
    read: str


class Child(Plain):
    read: str


class Empty(TypedDict):
    pass
"""


def test_a_typed_dict_field_named_by_a_string_is_keyed() -> None:
    sources = FrozenOrderedDict.of({
        PurePosixPath("a.py"): RECORD,
        PurePosixPath("b.py"): 'value = record.get("read")\n',
    })
    assert FrozenList.of(keyed(sources)) == (
        KeyedField(path=PurePosixPath("a.py"), line=6, name="read"),
    )


def test_a_field_of_a_qualified_typed_dict_is_keyed() -> None:
    sources = FrozenOrderedDict.of({
        PurePosixPath("a.py"): RECORD + 'key = "named"\n'
    })
    assert FrozenList.of(keyed(sources)) == (
        KeyedField(path=PurePosixPath("a.py"), line=11, name="named"),
    )


def test_a_field_named_nowhere_is_not_keyed() -> None:
    assert not keyed(FrozenOrderedDict.of({PurePosixPath("a.py"): RECORD}))
