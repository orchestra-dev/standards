from ast import parse
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator
lazy from pathlib import Path

import pytest
from librarian.shell.python_symbols import symbol_kinds
from standards_testkit.shells import context
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.result import Ok

from standards_python.languages.python import symbol_rules_judged
from standards_python.rules.record_fields import findings

IMPORTS: Final = """\
from queue import Queue
from types import SimpleNamespace
from typing import Annotated, Any, Callable, ClassVar, Literal, Optional

from std.collections import FrozenList, FrozenOrderedDict, Relation
from std.program import Flag, OneOf, Option, Positional
from std.record import error, record as row
from std.result import Ok, Err, Result
from std.schema import Length, Pattern, Range, Text, Whole

class Plain:
    pass
"""
NO_DECORATORS: Final = FrozenOrderedSet[str]()


def diagnoses(
    root: Path,
    text: str,
    *,
    decorators: OrderedSet[str] = NO_DECORATORS,
) -> Iterator[str]:
    tree = parse(text)
    kinds = symbol_kinds(tree, file=root / "app.py", root=root)
    return (
        finding.message
        for finding in findings(tree, kinds=kinds, decorators=decorators)
    )


@pytest.mark.parametrize(
    ("annotation", "invalid"),
    FrozenList(
        ("SimpleNamespace", "SimpleNamespace"),
        ("object", "object"),
        ("Any", "Any"),
        ("Plain", "Plain"),
        ("Queue[int]", "Queue[int]"),
        ("Callable[[int], str]", "Callable[[int], str]"),
        ("FrozenList[dict[str, int]]", "dict[str, int]"),
        ("Optional[int | list[int]]", "list[int]"),
        ('Annotated[list[int], "units"]', "list[int]"),
        ("Ok[list[int], str]", "list[int]"),
        ("Option[list[int]]", "list[int]"),
        ("OneOf[Plain | None]", "Plain"),
        ('"Later"', "Later"),
        ("Later", "Later"),
    ),
)
def test_record_fields_identify_the_first_non_value_type(
    tmp_path: Path,
    annotation: str,
    invalid: str,
) -> None:
    text = (
        f"{IMPORTS}\n@row\nclass Row:\n    value: {annotation}\n"
        "\nclass Later:\n    pass\n"
    )
    [message] = diagnoses(tmp_path, text)
    assert f"Row.value` holds `{invalid}`" in message
    assert "frozen collection" in message


def test_resolving_immutable_shapes_and_trusted_types(tmp_path: Path) -> None:
    text = f"""{IMPORTS}
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import IntEnum
from fractions import Fraction
from pathlib import Path, PurePath
from typing import ClassVar as Metadata, Never, NewType, TypeAlias, TypeVar

Legacy = TypeVar("Legacy")
Count = NewType("Count", int)

class Directory(Path):
    pass

class Status(IntEnum):
    OK = 0

class Failure(ValueError):
    pass

type Values[Item] = FrozenList[Item]
Pair: TypeAlias = tuple[int, str]

@row
class Entry[T]:
    primitive: None | bool | int | float | complex | str | bytes | range
    dates: date | datetime | time | timedelta
    numbers: Decimal | Fraction
    files: PurePath | Directory
    group: tuple[int, ...] | frozenset[str] | frozendict[str, str]
    status: Status
    reason: BaseException | Failure
    other: Annotated[tuple[int, ...], "units"]
    note: Literal["ready"]
    nested: "Values[Result[T, Failure]] | FrozenOrderedDict[str, Pair] | Err[str, Never]"
    related: Relation[str, Pair]
    ignored: "Metadata[object]"
    legacy: Legacy
    count: Count
"""
    assert FrozenList.of(diagnoses(tmp_path, text)) == ()


def test_field_kinds_hold_what_their_values_hold(tmp_path: Path) -> None:
    text = f"""{IMPORTS}
@row
class Chosen:
    number: Option[int]

@row
class Command:
    folder: Positional[str]
    names: Option[FrozenList[str]]
    quiet: Flag[Literal["quiet", "loud"]]
    chosen: OneOf[Chosen | None]
    title: Length[str]
    share: Range[float]
    revision: Pattern
"""
    assert FrozenList.of(diagnoses(tmp_path, text)) == ()


def test_named_value_types_are_record_values(tmp_path: Path) -> None:
    text = f"""{IMPORTS}
class Digest(Text, pattern="[0-9a-f]{{40}}"): ...

class Port(Whole, least=1): ...

@row
class Deployment:
    commit: Digest
    ports: FrozenList[Port]
"""
    assert FrozenList.of(diagnoses(tmp_path, text)) == ()


def test_resolving_imported_records_and_recursive_aliases(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "shapes.py").write_text(f"""{IMPORTS}
type Recursive[T] = T | FrozenList[Recursive[T]]
type Payload[T] = Annotated[Recursive[T], "source"]

@row
class Branch[T]:
    child: "Branch[T] | None"
    value: Payload[T]

@row
class Invalid:
    other: Invalid | None
    data: Foo

class Foo:
    pass

@row
class Derived(Invalid):
    number: int
""")
    text = f"""{IMPORTS}
from shapes import Branch as Imported, Derived

@row
class Row:
    good: Imported[str]
    specialized: Imported[dict[str, int]]
    recursive: Derived
"""
    first, second = diagnoses(tmp_path, text)
    assert "Row.specialized` holds `dict[str, int]`" in first
    assert "Row.recursive` holds `Foo`" in second


def test_only_resolved_declared_record_decorators_apply(tmp_path: Path) -> None:
    _ = (tmp_path / "model.py").write_text("def freeze(cls): return cls\n")
    text = f"""{IMPORTS}
from model import freeze as declared

def record(cls):
    return cls

class FrozenList:
    pass

@record
class Unchecked:
    value: object

@declared()
class Custom:
    value: FrozenList

@error
class Reason(Exception):
    value: object
"""
    custom, error = diagnoses(
        tmp_path, text, decorators=FrozenOrderedSet("model.freeze")
    )
    assert "Custom.value` holds `FrozenList`" in custom
    assert "Reason.value` holds `object`" in error


def test_generic_aliases_resolve_supplied_arguments_and_defaults(
    tmp_path: Path,
) -> None:
    text = f"""{IMPORTS}
type Labeled[T] = Annotated[int, T]
type WithDefault[T = dict[str, int]] = FrozenList[T]

@row
class Row:
    metadata: Labeled[dict[str, int]]
    explicit: WithDefault[str]
    defaulted: WithDefault
"""
    [message] = diagnoses(tmp_path, text)
    assert "Row.defaulted` holds `dict[str, int]`" in message


def test_declared_record_decorators_reach_the_symbol_check(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "pyproject.toml").write_text(
        '[tool.standards]\nrecord_decorators = ["model.freeze"]\n'
    )
    _ = (tmp_path / "model.py").write_text("def freeze(cls): return cls\n")
    _ = (tmp_path / "app.py").write_text("""\
from model import freeze as exported

@exported
class Row:
    held: object
""")
    result = symbol_rules_judged(
        context(tmp_path), files=(PurePosixPath("app.py"),)
    )
    assert isinstance(result, Ok)
    [finding] = result.value.findings
    assert finding.rule == "record-field-value-type"
    assert "Row.held` holds `object`" in finding.message


def test_inherited_fields_are_checked_at_each_record_declaration(
    tmp_path: Path,
) -> None:
    text = f"""{IMPORTS}
@row
class Box[T]:
    value: T

@row
class Bad(Box[list[int]]):
    pass

@row
class Middle[T](Box[T]):
    pass

@row
class Distant(Middle[dict[str, int]]):
    pass

@row
class Overridden(Box[list[int]]):
    value: str
"""
    direct, distant = diagnoses(tmp_path, text)
    assert "Bad.value` holds `list[int]`" in direct
    assert "Distant.value` holds `dict[str, int]`" in distant


def test_inherited_field_overrides_follow_method_resolution_order(
    tmp_path: Path,
) -> None:
    text = f"""{IMPORTS}
@row
class Ancestor:
    value: object

@row
class Left(Ancestor):
    pass

@row
class Right(Ancestor):
    value: str

@row
class Diamond(Left, Right):
    pass
"""
    original, inherited = diagnoses(tmp_path, text)
    assert "Ancestor.value` holds `object`" in original
    assert "Left.value` holds `object`" in inherited
