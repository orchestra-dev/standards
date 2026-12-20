from std.codec import JsonValue
from std.collections import FrozenOrderedDict


def json_table(value: JsonValue) -> FrozenOrderedDict[str, JsonValue]:
    match value:
        case {**fields}:
            return FrozenOrderedDict.of(fields)
        case _:
            return FrozenOrderedDict()
