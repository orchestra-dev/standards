import pytest
from std.collections import FrozenList

from tests.serde_samples import CANNON, WIRE_ENUM
from tests.test_serde_rules import diagnosed


def test_cannon_fixture_repeats_the_accepted_labels_in_the_error() -> None:
    assert diagnosed(CANNON) == (("serde-wire-enum", 9),)


def test_derived_wire_enum_maps_every_case_without_repeating_labels() -> None:
    assert not diagnosed(WIRE_ENUM)


@pytest.mark.parametrize(
    ("original", "changed"),
    FrozenList((
        ("use serde::", "use local::"),
        (
            "String::deserialize(deserializer)",
            "Record::deserialize(deserializer)",
        ),
        ("match name.as_str()", "match validated.as_str()"),
        ("serde::de::Error", "crate::de::Error"),
        ("                    other,", "                    name.as_str(),"),
        ('                        "Xray",', '                        "X-Ray",'),
        ('            "Xray" =>', '            "Xray" if usable() =>'),
        ('            "Xray" =>', '            "Xray" | _ =>'),
        ("            other => {", "            other if usable(other) => {"),
        (
            "            other => {",
            "            other => parse_extended(other).or_else(|| {",
        ),
    )),
)
def test_the_rule_requires_a_closed_serde_vocabulary(
    original: str,
    changed: str,
) -> None:
    assert not diagnosed(CANNON.replace(original, changed))
