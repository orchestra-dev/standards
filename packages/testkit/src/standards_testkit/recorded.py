from functools import reduce
from json import dumps
from typing import Final, assert_never, final
lazy from collections.abc import Iterable

from checks.base.pins import PinName
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import Malformed
lazy from checks.base.collections import (
    Membership,
    ReadableCollection,
    ReadableMapping,
)
lazy from checks.base.pins import Pins

PROJECT: Final = "/project"
LOGS: Final = "/logs"


@final
@record
class Output:
    status: int
    text: str


@final
@record
class Recording:
    tools: FrozenOrderedDict[PinName, str]
    outputs: FrozenOrderedDict[str, Output]


def encoded(recording: Recording) -> str:
    fields = FrozenOrderedDict.of({
        "tools": recording.tools,
        "outputs": FrozenOrderedDict.of({
            name: FrozenOrderedDict.of({
                "status": output.status,
                "text": output.text,
            })
            for name, output in recording.outputs.items()
        }),
    })
    return f"{dumps(fields, indent=2, sort_keys=True, default=dict)}\n"


def stale_pins(
    name: str,
    *,
    recording: Recording,
    versions: Pins,
    command: str,
) -> FrozenList[str]:
    return FrozenList(
        " ".join((
            f"{name}: recorded with {pin}={version}, but tools.env pins",
            f"{pin}={versions.version(pin)}; fix: run {command}",
        ))
        for pin, version in recording.tools.items()
        if versions.version(pin) != version
    )


def basename(word: str) -> str:
    _, _, value = word.rpartition("=")
    _, _, name = value.rpartition("/")
    return name


def named(words: Iterable[object]) -> FrozenList[str]:
    return FrozenList(basename(word) for word in words if isinstance(word, str))


def portable(text: str, *, places: OrderedMapping[str, str]) -> str:
    return reduce(
        lambda text, place: text.replace(*place),
        places.items(),
        text,
    )


def output_of(
    name: str,
    *,
    text: str,
    statuses: OrderedMapping[str, int],
) -> Result[tuple[str, Output], Malformed]:
    match statuses.get(name):
        case None:
            fix = "print it to stdout or name it in the arguments of the command that writes it"
            return Err(
                Malformed(
                    message=f"{name}: no command the check ran wrote it, so its status is unknown; fix: {fix}",
                ),
            )
        case status:
            return Ok((name, Output(status=status, text=text)))


def recording_of[PinsUsed: Iterable[PinName]](
    texts: OrderedMapping[str, str],
    *,
    statuses: OrderedMapping[str, int],
    outputs: OrderedMapping[str, PinsUsed],
    versions: Pins,
) -> Result[Recording, Malformed]:
    match found := collected(
        output_of(name, text=text, statuses=statuses)
        for name, text in texts.items()
    ):
        case Ok(written):
            return Ok(
                Recording(
                    tools=FrozenOrderedDict.of({
                        pin: versions.version(pin)
                        for name, pins in outputs.items()
                        if name in texts
                        for pin in pins
                    }),
                    outputs=FrozenOrderedDict(written),
                ),
            )
        case Err():
            return Err(found.error)
        case _:
            assert_never(found)


def overlaid(
    baseline: ReadableMapping[str, str],
    *,
    files: ReadableMapping[str, str],
    removed: Membership[str],
) -> FrozenOrderedDict[str, str]:
    merged = FrozenOrderedDict(baseline.items()) | FrozenOrderedDict(
        files.items()
    )
    return FrozenOrderedDict(
        (path, text) for path, text in merged.items() if path not in removed
    )


def edited(
    statuses: ReadableMapping[str, int], *, kinds: int
) -> FrozenList[str]:
    return FrozenList(
        path for path, status in statuses.items() if status & kinds
    )


def untouched(changed: ReadableCollection[str]) -> None:
    if changed:
        message = f"the run changed the files {', '.join(changed)}"
        raise RuntimeError(message)
