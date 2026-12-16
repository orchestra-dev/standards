import re
from functools import cache
from typing import Final, Protocol, final, override
lazy from collections.abc import Callable

import yaml
from std.codec import as_type, json
from std.result import Err, Ok, Result, catching
from std.schema import Malformed

BOOL: Final = "tag:yaml.org,2002:bool"
CORE_BOOL: Final = re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$")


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
            return as_type[schema](contents)
        case _:
            return Err(Malformed(message="Invalid YAML"))


def decode_data[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    return (
        json.decode(text) >> as_type[dict[str, json.Value]] >> as_type[schema]
    )
