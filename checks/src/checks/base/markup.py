from std.record import record
lazy from std.collections import FrozenList, FrozenOrderedDict


@record
class XmlElement:
    tag: str
    attributes: FrozenOrderedDict[str, str]
    children: FrozenList[XmlElement]

    def attribute(self, name: str) -> str:
        return self.attributes.get(name, "")
