import checks.base
import checks.rules.repository
from checks.base.exceptions import EXCEPTION_DOCUMENT
from checks.base.schema import JSON_TABLE
from std.collections import FrozenList

from standards_testkit.declarations import declared_schema_names, schema_names


def test_a_schema_is_named_where_the_source_constructs_it() -> None:
    text = 'A = Schema(name="A", form="toml")\nB = Other(name="B")\n'
    assert FrozenList.of(schema_names(text)) == FrozenList("A")


def test_the_declared_schemas_are_those_the_modules_construct() -> None:
    base = FrozenList.of(declared_schema_names(checks.base))
    assert EXCEPTION_DOCUMENT.name in base
    assert JSON_TABLE.name in base
    both = FrozenList.of(
        declared_schema_names(checks.base, checks.rules.repository)
    )
    assert all(name in both for name in base)
    assert len(both) > len(base)
    assert not FrozenList.of(declared_schema_names())
