from std.codec import json
from std.collections import FrozenOrderedDict


def json_table(value: json.Value) -> FrozenOrderedDict[str, json.Value]:
    match value:
        case {**fields}:
            return FrozenOrderedDict.of(fields)
        case _:
            return FrozenOrderedDict()
