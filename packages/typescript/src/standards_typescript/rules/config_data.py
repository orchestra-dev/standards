from checks.base.collections import ReadableMapping
from std.collections import FrozenOrderedDict
lazy from std.schema import JsonValue


def json_table(value: JsonValue) -> ReadableMapping[str, JsonValue]:
    return value if isinstance(value, ReadableMapping) else FrozenOrderedDict()
