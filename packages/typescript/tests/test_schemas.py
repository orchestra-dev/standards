from checks.base.package_json import PACKAGE_MANIFEST
from checks.runtime import schemas
from standards_testkit.declarations import declared_schema_names
from std.collections import FrozenOrderedSet

import standards_typescript.rules
from standards_typescript.languages.typescript import DECODERS


def test_the_language_adds_package_json_and_its_rules_schemas() -> None:
    declared = declared_schema_names(standards_typescript.rules)
    added = FrozenOrderedSet.of(DECODERS) - FrozenOrderedSet.of(
        schemas.DECODERS
    )
    assert sorted((*declared, PACKAGE_MANIFEST.name)) == sorted(added)
