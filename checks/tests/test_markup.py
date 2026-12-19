from typing import Final

import pytest
from checks.base.markup import XmlElement
from checks.runtime.markup import decode_xml
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok

from tests.web_fixtures import web_fixture


def test_xml_decodes_into_nested_elements_with_their_attributes() -> None:
    leaf = XmlElement(
        tag="b",
        attributes=FrozenOrderedDict.of({"x": "1"}),
        children=FrozenList(),
    )
    nested = XmlElement(
        tag="c",
        attributes=FrozenOrderedDict(),
        children=FrozenList((leaf,)),
    )
    assert decode_xml(
        web_fixture(
            "test_markup/xml-decodes-into-nested-elements-with-their-attributes.xml"
        )
    ) == Ok(
        XmlElement(
            tag="a",
            attributes=FrozenOrderedDict(),
            children=FrozenList((leaf, nested)),
        ),
    )


EXPANDING_ENTITIES: Final = "".join((
    '<!DOCTYPE a [<!ENTITY a0 "xxxxxxxxxx">',
    *(
        f'<!ENTITY a{level} "{f"&a{level - 1};" * 10}">'
        for level in range(1, 10)
    ),
    "]><a>&a9;</a>",
))


@pytest.mark.parametrize(
    ("text", "error"),
    FrozenList((
        ("", "Invalid XML at line 1, column 1"),
        (
            web_fixture(
                "test_markup/xml-refuses-malformed-text-and-entities-it-would-resolve.xml"
            ),
            "Invalid XML at line 1, column 4",
        ),
        (
            '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>',
            "Refused XML: EntitiesForbidden",
        ),
        (EXPANDING_ENTITIES, "Refused XML: EntitiesForbidden"),
    )),
)
def test_xml_refuses_malformed_text_and_entities_it_would_resolve(
    text: str,
    error: str,
) -> None:
    found = decode_xml(text)
    assert isinstance(found, Err)
    assert found.error.message.startswith(error)


def test_an_absent_attribute_reads_as_empty() -> None:
    element = XmlElement(
        tag="a",
        attributes=FrozenOrderedDict.of({"x": "1"}),
        children=FrozenList(),
    )
    assert (element.attribute("x"), element.attribute("y")) == ("1", "")
