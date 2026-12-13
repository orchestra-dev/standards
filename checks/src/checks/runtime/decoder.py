import re
from functools import cache
from json import dumps
from re import MULTILINE
from typing import Final, Protocol, final, override
lazy from collections.abc import Callable, Mapping

import yaml
from std.collections import FrozenOrderedDict
from std.decode import decoded_json, validated
from std.result import Err, Ok, Result, catching
from std.schema import JsonValue, Malformed

BOOL: Final = "tag:yaml.org,2002:bool"
CORE_BOOL: Final = re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$")
ENV_LINE: Final = re.compile(r"^([A-Z_]+)=(.*)$", MULTILINE)


class Reader(Protocol):
    def __call__[T](
        self,
        text: str,
        schema: type[T],
        /,
    ) -> Result[T, Malformed]: ...


def decode_env[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    lines = FrozenOrderedDict(ENV_LINE.findall(text))
    return decoded_json(dumps(lines, default=dict), schema)


type YamlLoad = Callable[[str, type[yaml.SafeLoader]], object]


class Resolving(Protocol):
    def resolve(
        self,
        kind: type[yaml.Node],
        value: str | None,
        implicit: tuple[bool, bool],
        /,
    ) -> str: ...


def _core_tag(
    base: Resolving,
    *,
    kind: type[yaml.Node],
    value: str | None,
    implicit: tuple[bool, bool],
) -> str:
    tag = base.resolve(kind, value, implicit)
    loose = value is not None and CORE_BOOL.match(value) is None
    return (
        yaml.resolver.BaseResolver.DEFAULT_SCALAR_TAG
        if tag == BOOL and loose
        else tag
    )


@cache
def _yaml_loader() -> type[yaml.SafeLoader]:
    @final
    class CoreLoader(yaml.SafeLoader):
        @override
        def resolve(
            self,
            kind: type[yaml.Node],
            value: str | None,
            implicit: tuple[bool, bool],
        ) -> str:
            return _core_tag(super(), kind=kind, value=value, implicit=implicit)

    return CoreLoader


def _yaml_contents(load: YamlLoad, *, text: str) -> object:
    return load(text, _yaml_loader())


@catching(yaml.YAMLError)
def _yaml_loaded(text: str) -> object:
    return _yaml_contents(yaml.load, text=text)


def decode_yaml[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    match _yaml_loaded(text):
        case Ok(contents):
            return validated(contents, schema)
        case _:
            return Err(Malformed(message="Invalid YAML"))


def decode_data[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    parsed = decoded_json(text, Mapping[str, JsonValue])
    if isinstance(parsed, Err):
        return Err(parsed.error)
    return validated(parsed.value, schema)
