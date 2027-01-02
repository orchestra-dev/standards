import standards_python.rules
from checks.runtime import schemas
from standards_python.languages.python import DECODERS
from standards_testkit.declarations import declared_schema_names
from std.collections import FrozenOrderedSet


def test_the_language_adds_every_schema_its_rules_declare() -> None:
    declared = declared_schema_names(standards_python.rules)
    added = FrozenOrderedSet.of(DECODERS) - FrozenOrderedSet.of(
        schemas.DECODERS
    )
    assert sorted(declared) == sorted(added)
