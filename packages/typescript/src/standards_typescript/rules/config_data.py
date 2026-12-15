from typing import TypeGuard

from std.collections import FrozenOrderedDict
lazy from checks.base.collections import ReadableMapping
lazy from std.schema import JsonValue


def is_json_table(
    value: JsonValue,
) -> TypeGuard[ReadableMapping[str, JsonValue]]:
    match value:
        case {}:
            return True
        case _:
            return False


def json_table(value: JsonValue) -> ReadableMapping[str, JsonValue]:
    return (
        value if is_json_table(value) else FrozenOrderedDict[str, JsonValue]()
    )
