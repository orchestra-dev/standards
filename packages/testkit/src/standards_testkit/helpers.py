from dataclasses import replace
from json import dumps
from os import defpath, devnull
from pathlib import PurePosixPath
from typing import Final, assert_never
lazy from collections.abc import Iterable

from checks.base import exceptions
from checks.base.exceptions import EXCEPTIONS
from checks.base.git_index import GitFailure
from checks.base.items import ItemName
from checks.cli import files_of
from checks.plan import command_checks
from checks.plan.command_checks import CommandChecks
from checks.runtime.installed_tools import PIN_FILES, read_pins, standards
from checks.runtime.package import languages
from checks.runtime.schemas import (
    decode_checks,
    decode_exceptions,
    decode_package,
)
from std import decode
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    Membership,
    OrderedMapping,
    ReadableMapping,
)
from std.result import Err, Ok, Result
from std.schema import JsonValue, Malformed
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.package_json import PackageManifest
lazy from checks.base.pins import PinName, Pins
lazy from checks.base.values import Outcome

NO_ENVIRONMENT: Final = FrozenOrderedDict[str, str]()
FIXTURE: Final = "fixture"
FIXTURE_EMAIL: Final = "fixture@example.com"
STANDARDS: Final = standards()


def git_environment(path: str = defpath) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({
        "PATH": path,
        "GIT_CONFIG_GLOBAL": devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": FIXTURE,
        "GIT_AUTHOR_EMAIL": FIXTURE_EMAIL,
        "GIT_COMMITTER_NAME": FIXTURE,
        "GIT_COMMITTER_EMAIL": FIXTURE_EMAIL,
    })


GIT: Final = git_environment()


def posix_paths(names: Iterable[str]) -> FrozenList[PurePosixPath]:
    return FrozenList(map(PurePosixPath, names))


def entry(path: str, *, rule: str, reason: str = "r") -> str:
    return f'[[exception]]\npath = "{path}"\nrule = "{rule}"\nreason = "{reason}"\n'


def dotted(name: str) -> ItemName:
    return ItemName(segments=FrozenList(name.split(".")))


def load(text: str | None) -> Exceptions:
    return exceptions.load(
        decode_exceptions(text) if text is not None else None,
    )


def load_command_checks(
    text: str | None,
    *,
    language: str,
    packages: Membership[str] | None,
) -> CommandChecks:
    return command_checks.load(
        decode_checks(text) if text is not None else None,
        language=language,
        packages=packages,
    )


def ok[T, E](result: Result[T, E]) -> T:
    match result:
        case Ok(value):
            return value
        case Err(error):
            raise AssertionError(error)
        case _:
            assert_never(result)


def pin_files() -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (name, (STANDARDS / name).read_text(encoding="utf-8"))
        for name in PIN_FILES
    )


PINS: Final = ok(read_pins(STANDARDS))
LANGUAGES: Final = FrozenOrderedDict(files_of(languages()))
NO_REPOSITORY: Final = Err(GitFailure(message="no Git repository at /outside"))


def pinned(changed: OrderedMapping[PinName, str], *, base: Pins = PINS) -> Pins:
    return replace(base, **changed)


def decode_json[T](text: str, *, schema: type[T]) -> T:
    return ok(decode.decoded_json(text, schema))


def as_json[V](value: OrderedMapping[str, V]) -> OrderedMapping[str, JsonValue]:
    decoded = decode_json(
        dumps(value, default=dict), schema=dict[str, JsonValue]
    )
    return FrozenOrderedDict.of(decoded)


def decode_toml[T](text: str, *, schema: type[T]) -> T:
    return ok(decode.decoded_toml(text, schema))


def manifests(
    texts: ReadableMapping[str, str],
) -> OrderedMapping[str, Result[PackageManifest, Malformed]]:
    return FrozenOrderedDict(
        (path, decode_package(text)) for path, text in texts.items()
    )


def excepted(texts: ReadableMapping[str, str]) -> Exceptions:
    return load(texts.get(EXCEPTIONS))


def lines(outcome: Outcome) -> FrozenList[str]:
    return outcome.lines
