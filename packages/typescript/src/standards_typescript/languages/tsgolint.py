from pathlib import Path, PurePosixPath
from typing import Literal, NotRequired, TextIO, TypedDict
lazy from collections.abc import Iterator

import std.files
import std.result
from checks.base.schema import FrozenJsonValue
from std import blocking
from std.codec import Json, JsonValue, Utf8
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.command import Argv, shown, status_of
from std.effect import Environment, Steps, collected, do, effect
from std.files import FileKind, file_kind
from std.result import Err, Ok, Result
from std.schema import Malformed
from std.stream import step

from standards_typescript.languages.typescript import COMPILER
from standards_typescript.rules.tsgolint import (
    FileRules,
    Headless,
    Launch,
    Merged,
    Overlay,
    overlay,
)


class CompilerOptions(TypedDict, extra_items=JsonValue):
    typeRoots: FrozenList[str]


class MergedConfig(TypedDict, extra_items=JsonValue):
    extends: tuple[str, str]
    compilerOptions: CompilerOptions


class Rule(TypedDict, extra_items=JsonValue):
    name: str
    options: NotRequired[JsonValue]


class RulesPayload(TypedDict, extra_items=JsonValue):
    file_paths: FrozenList[str]
    rules: FrozenList[Rule]


class HeadlessPayload(TypedDict, extra_items=JsonValue):
    version: Literal[2]
    configs: FrozenList[RulesPayload]
    source_overrides: FrozenOrderedDict[str, str] | None


class ResolvedConfig(TypedDict, extra_items=JsonValue):
    files: NotRequired[FrozenList[str]]


def frozen_json(value: JsonValue) -> FrozenJsonValue:
    match value:
        case str() | int() | float() | None:
            return value
        case {**document}:
            ordered = FrozenOrderedDict.of(document)
            return FrozenOrderedDict.of_pairs(frozen_document(ordered))
        case _:
            return FrozenList.of(map(frozen_json, value))


def frozen_document(
    document: OrderedMapping[str, JsonValue],
) -> Iterator[tuple[str, FrozenJsonValue]]:
    return ((name, frozen_json(value)) for name, value in document.items())


@step
def merged_of(config: MergedConfig) -> Merged:
    document = FrozenOrderedDict.of(config)
    return Merged(
        extends=config.get("extends"),
        document=FrozenOrderedDict.of_pairs(frozen_document(document)),
    )


def file_rules(rules: RulesPayload) -> FileRules:
    document = FrozenOrderedDict.of(rules)
    return FileRules(
        files=FrozenList.of(
            PurePosixPath(path) for path in rules.get("file_paths")
        ),
        document=FrozenOrderedDict.of_pairs(frozen_document(document)),
    )


def headless_of(payload: HeadlessPayload) -> Headless:
    document = FrozenOrderedDict.of(payload)
    return Headless(
        configs=FrozenList.of(
            file_rules(config) for config in payload.get("configs")
        ),
        source_overrides=payload.get("source_overrides") or FrozenOrderedDict(),
        document=FrozenOrderedDict.of_pairs(frozen_document(document)),
    )


def merged_config(text: str) -> Result[Merged, Malformed]:
    return Json(MergedConfig).parse(text) >> merged_of


@std.result.do
def resolved_files(
    found: Result[ResolvedConfig, Malformed],
) -> std.result.Steps[FrozenList[PurePosixPath], Malformed]:
    config = yield from found
    return FrozenList.of(
        PurePosixPath(path) for path in config.get("files", ())
    )


@effect
async def read(path: Path) -> Result[str | None, Malformed | OSError]:
    match await (path >> file_kind):
        case Err(FileNotFoundError() | NotADirectoryError()):
            return Ok(None)
        case Err(error):
            return Err(error)
        case Ok(FileKind.REGULAR):
            match await (path >> std.files.read(bytes)):
                case Err(error):
                    return Err(error)
                case content:
                    match Utf8.parse(content.value):
                        case Ok(text):
                            return Ok(normalized_text(text))
                        case failure:
                            return Err(failure.error)
        case _:
            return Ok(None)


def normalized_text(text: str) -> str:
    return text.replace("\r\n", "\n")


@effect
async def overlaid(
    launch: Launch,
    *,
    original: Path,
    cwd: Path,
) -> Result[Overlay, Malformed | OSError]:
    paths = (
        Path(launch.merged),
        original,
        Path(launch.included),
        Path(launch.resolved),
    )
    match await collected(map(read, paths)):
        case Err(error):
            return Err(error)
        case Ok(
            (
                str() as merged,
                str() as compiler,
                str() as included,
                str() as resolved,
            )
        ):
            files = resolved_files(Json(ResolvedConfig).parse(resolved))
            return Ok(
                Overlay(
                    merged_path=PurePosixPath(launch.merged),
                    merged=merged_config(merged),
                    original=compiler,
                    included=included,
                    resolved=files,
                    cwd=cwd,
                ),
            )
        case _:
            missing = f"reads {', '.join(map(str, paths))}, and one of them is missing"
            return Err(Malformed(message=missing))


@do
def tsgolint(
    text: str,
    *,
    flags: OrderedSequence[str],
    stdin: TextIO,
    cwd: Path,
) -> Steps[int, Malformed | OSError, Environment]:
    launch = yield from Json(Launch).parse(text)
    original = cwd / COMPILER
    found = yield from overlaid(launch, original=original, cwd=cwd)
    incoming = yield from blocking.call(
        std.result.catching(OSError)(stdin.read)
    )
    payload = yield from Json(HeadlessPayload).parse(incoming)
    headless = headless_of(payload)
    outcome = yield from overlay(found, headless=Ok(headless))
    for line in outcome.lines:
        if status := (
            yield from Argv.of(launch.binary, *flags)
            >> shown(stdin=line)
            >> status_of
        ):
            return status
    return outcome.status


@do
def requested(
    given: OrderedSequence[str],
    *,
    stdin: TextIO,
    cwd: Path,
) -> Steps[int | None, Malformed | OSError, Environment]:
    if not given:
        return None
    launcher, *flags = given
    settings = yield from read(cwd / f"{launcher}.json")
    if settings is None:
        return None
    status = yield from tsgolint(
        settings, flags=FrozenList.of(flags), stdin=stdin, cwd=cwd
    )
    return status
