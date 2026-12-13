from typing import Protocol
lazy from collections.abc import Iterator, Mapping

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok, Result, catching
from std.schema import Malformed

from checks.base.markup import XmlElement


class Element(Protocol):
    @property
    def tag(self) -> str: ...

    @property
    def attrib(self) -> Mapping[str, str]: ...

    def __iter__(self) -> Iterator[Element]: ...


def xml_element(element: Element) -> XmlElement:
    return XmlElement(
        tag=element.tag,
        attributes=FrozenOrderedDict.of(element.attrib),
        children=FrozenList(xml_element(child) for child in element),
    )


@catching(ParseError, DefusedXmlException)
def parsed_xml(text: str) -> Element:
    return fromstring(text)


def decode_xml(text: str) -> Result[XmlElement, Malformed]:
    match parsed_xml(text):
        case Ok(root):
            return Ok(xml_element(root))
        case Err(ParseError() as error):
            line, column = error.position
            message = f"Invalid XML at line {line}, column {column + 1}"
            return Err(Malformed(message=message))
        case refused:
            message = f"Refused XML: {refused.error}"
            return Err(Malformed(message=message))
