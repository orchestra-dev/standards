from pathlib import Path, PurePosixPath
from typing import Literal, NotRequired, TextIO, TypedDict
lazy from collections.abc import Iterator

from checks.base.schema import FrozenJsonValue
from std.codec import as_type, decode_text, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.command import command_status
from std.effect import Steps, collected, do, effect, settled, threaded
from std.files import FileKind, file_kind, read_bytes
from std.result import Err, Ok, Result
from std.schema import Malformed

from standards_typescript.languages.typescript import COMPILER
from standards_typescript.rules.tsgolint import (
    FileRules,
    Headless,
    Launch,
    Merged,
    Overlay,
    overlay,
)


class CompilerOptions(TypedDict, extra_items=json.Value):
    typeRoots: FrozenList[str]


class MergedConfig(TypedDict, extra_items=json.Value):
    extends: tuple[str, str]
    compilerOptions: CompilerOptions


class Rule(TypedDict, extra_items=json.Value):
    name: str
    options: NotRequired[json.Value]


class RulesPayload(TypedDict, extra_items=json.Value):
    file_paths: FrozenList[str]
    rules: FrozenList[Rule]


class HeadlessPayload(TypedDict, extra_items=json.Value):
    version: Literal[2]
    configs: FrozenList[RulesPayload]
    source_overrides: FrozenOrderedDict[str, str] | None


class ResolvedConfig(TypedDict, extra_items=json.Value):
    files: NotRequired[FrozenList[str]]


def frozen_json(value: json.Value) -> FrozenJsonValue:
    match value:
        case str() | int() | float() | None:
            return value
        case {**document}:
            return FrozenOrderedDict(
                frozen_document(FrozenOrderedDict.of(document))
            )
        case _:
            return FrozenList(map(frozen_json, value))


def frozen_document(
    document: OrderedMapping[str, json.Value],
) -> Iterator[tuple[str, FrozenJsonValue]]:
    return ((name, frozen_json(value)) for name, value in document.items())


def merged_of(config: MergedConfig) -> Merged:
    return Merged(
        extends=config.get("extends"),
        document=FrozenOrderedDict(
            frozen_document(FrozenOrderedDict.of(config))
        ),
    )


def file_rules(rules: RulesPayload) -> FileRules:
    return FileRules(
        files=FrozenList(map(PurePosixPath, rules.get("file_paths"))),
        document=FrozenOrderedDict(
            frozen_document(FrozenOrderedDict.of(rules))
        ),
    )


def headless_of(payload: HeadlessPayload) -> Headless:
    return Headless(
        configs=FrozenList(map(file_rules, payload.get("configs"))),
        source_overrides=payload.get("source_overrides") or FrozenOrderedDict(),
        document=FrozenOrderedDict(
            frozen_document(FrozenOrderedDict.of(payload))
        ),
    )


def resolved_files(config: ResolvedConfig) -> Iterator[PurePosixPath]:
    return map(PurePosixPath, config.get("files", ()))


@effect
async def read(path: Path) -> Result[str | None, Malformed | OSError]:
    match await file_kind(path):
        case Err(FileNotFoundError() | NotADirectoryError()):
            return Ok(None)
        case Err(error):
            return Err(error)
        case Ok(FileKind.REGULAR):
            match await read_bytes(path):
                case Err(error):
                    return Err(error)
                case content:
                    return decode_text(content.value) >> normalized_text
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
            return Ok(
                Overlay(
                    merged_path=PurePosixPath(launch.merged),
                    merged=json.decode(merged)
                    >> as_type[MergedConfig]
                    >> merged_of,
                    original=compiler,
                    included=included,
                    resolved=json.decode(resolved)
                    >> as_type[ResolvedConfig]
                    >> resolved_files
                    >> FrozenList[PurePosixPath],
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
) -> Steps[int, Malformed | OSError]:
    launch = yield from settled(json.decode(text) >> as_type[Launch])
    original = cwd / COMPILER
    found = yield from overlaid(launch, original=original, cwd=cwd)
    incoming = yield from threaded(stdin.read, catching=OSError)
    headless = json.decode(incoming) >> as_type[HeadlessPayload] >> headless_of
    outcome = yield from settled(overlay(found, headless=headless))
    for payload in outcome.lines:
        if status := (
            yield from command_status((launch.binary, *flags), stdin=payload)
        ):
            return status
    return outcome.status


@do
def requested(
    given: OrderedSequence[str],
    *,
    stdin: TextIO,
    cwd: Path,
) -> Steps[int | None, Malformed | OSError]:
    if not given:
        return None
    launcher, *flags = given
    settings = yield from read(cwd / f"{launcher}.json")
    if settings is None:
        return None
    status = yield from tsgolint(
        settings, flags=FrozenList(flags), stdin=stdin, cwd=cwd
    )
    return status
