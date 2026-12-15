import sys
from pathlib import Path, PurePosixPath
from typing import Literal, NotRequired, TextIO, TypedDict
lazy from collections.abc import Iterator

from checks.runtime import process
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    ReadableMapping,
    ReadableSequence,
)
from std.decode import decoded_json
from std.effect import Steps, do, settled
from std.result import Err, Ok, Result
from std.runtime import run
from std.schema import FrozenJsonValue, JsonValue, Malformed

from standards_typescript.languages.typescript import COMPILER, TSGOLINT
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
            return FrozenOrderedDict(frozen_document(document))
        case _:
            return FrozenList(map(frozen_json, value))


def frozen_document(
    document: ReadableMapping[str, JsonValue],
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


def read(path: str) -> str | None:
    if not Path(path).is_file():
        return None
    return Path(path).read_bytes().decode().replace("\r\n", "\n")


def overlaid(
    launch: Launch,
    *,
    original: str,
    cwd: str,
) -> Result[Overlay, Malformed]:
    paths = (launch.merged, original, launch.included, launch.resolved)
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
                    merged=decoded_json(merged, MergedConfig) >> merged_of,
                    original=compiler,
                    included=included,
                    resolved=decoded_json(resolved, ResolvedConfig)
                    >> resolved_files
                    >> FrozenList[PurePosixPath],
                    cwd=cwd,
                ),
            )
        case _:
            missing = f"reads {', '.join(paths)}, and one of them is missing"
            return Err(Malformed(message=missing))


def refused(error: Malformed) -> int:
    _ = sys.stderr.write(f"{TSGOLINT}: {error.message}\n")
    return 1


@do
def tsgolint(
    text: str,
    *,
    flags: ReadableSequence[str],
    stdin: TextIO,
    cwd: str,
) -> Steps[int, Malformed]:
    launch = yield from settled(decoded_json(text, Launch))
    original = str(Path(cwd, COMPILER))
    found = yield from settled(overlaid(launch, original=original, cwd=cwd))
    headless = decoded_json(stdin.read(), HeadlessPayload) >> headless_of
    outcome = yield from settled(overlay(found, headless=headless))
    for payload in outcome.lines:
        if status := process.pipe(payload.encode(), launch.binary, *flags):
            return status
    return outcome.status


def launched(given: ReadableSequence[str], *, stdin: TextIO, cwd: str) -> int:
    match given:
        case [launcher, *flags] if Path(cwd, f"{launcher}.json").is_file():
            text = Path(cwd, f"{launcher}.json").read_text(encoding="utf-8")
            flow = tsgolint(text, flags=flags, stdin=stdin, cwd=cwd) | refused
            return run(flow).value
        case _:
            told = (
                f"{TSGOLINT}: run it through the TypeScript lint, which gives"
                " it the file of its settings\n"
            )
            _ = sys.stderr.write(told)
            return 2


def main() -> int:
    _, *given = sys.argv
    return launched(given, stdin=sys.stdin, cwd=str(Path.cwd()))
