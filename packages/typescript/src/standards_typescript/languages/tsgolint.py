import sys
from pathlib import Path, PurePosixPath
from typing import Literal, NotRequired, TextIO, TypedDict
lazy from collections.abc import Iterator

from checks.base.schema import FrozenJsonValue
from std.codec import as_type, json
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.command import command_status
from std.effect import Steps, do, settled
from std.result import Err, Ok, Result
from std.runtime import run
from std.schema import Malformed

from standards_typescript.languages.typescript import COMPILER, TSGOLINT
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


def read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_bytes().decode().replace("\r\n", "\n")


def overlaid(
    launch: Launch,
    *,
    original: Path,
    cwd: Path,
) -> Result[Overlay, Malformed]:
    paths = (
        Path(launch.merged),
        original,
        Path(launch.included),
        Path(launch.resolved),
    )
    match FrozenList(read(path) for path in paths):
        case (
            str() as merged,
            str() as compiler,
            str() as included,
            str() as resolved,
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


def refused(error: Malformed) -> int:
    _ = sys.stderr.write(f"{TSGOLINT}: {error.message}\n")
    return 1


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
    found = yield from settled(overlaid(launch, original=original, cwd=cwd))
    headless = (
        json.decode(stdin.read()) >> as_type[HeadlessPayload] >> headless_of
    )
    outcome = yield from settled(overlay(found, headless=headless))
    for payload in outcome.lines:
        if status := (
            yield from command_status((launch.binary, *flags), stdin=payload)
        ):
            return status
    return outcome.status


def launched(given: OrderedSequence[str], *, stdin: TextIO, cwd: Path) -> int:
    if given:
        launcher, *flags = given
        settings = cwd / f"{launcher}.json"
        if settings.is_file():
            text = settings.read_text(encoding="utf-8")
            flow = (
                tsgolint(
                    text, flags=FrozenList(flags), stdin=stdin, cwd=cwd
                ).on(Malformed)
                | refused
            )
            match flow > run:
                case Err(error):
                    raise error
                case completed:
                    return completed.value
    told = (
        f"{TSGOLINT}: run it through the TypeScript lint, which gives"
        " it the file of its settings\n"
    )
    _ = sys.stderr.write(told)
    return 2


def main() -> int:
    _, *given = sys.argv
    return launched(FrozenList(given), stdin=sys.stdin, cwd=Path.cwd())
