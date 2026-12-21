from std.codec import Json, Yaml
from std.result import Result
from std.schema import Malformed


def decode_yaml[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    return Yaml(schema).parse(text)


def decode_data[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    return Json(schema).parse(text)
