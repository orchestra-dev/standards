from collections.abc import Mapping
from pathlib import Path
from typing import Final
lazy from collections.abc import Sequence

from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.base.pins import PinName, Pins
from checks.plan.declaration import Finished, Invocation
from checks.plan.tools import Tool, mismatch, probe
from checks.runtime.decoder import decode_env
lazy from checks.runtime.shell import Shell

PINS: Final = "tools.env"
RUNTIME: Final = FrozenList((
    Tool(
        pin="UV",
        version=FrozenList(("uv", "--version")),
        install="uv self update {}",
    ),
    Tool(
        pin="PYTHON",
        version=FrozenList(("uv", "run", "--no-project", "-q", "python", "-V")),
        install="uv python install {}",
    ),
))


def decode_pins(text: str) -> Result[Pins, Malformed]:
    pins = decode_env(text, schema=Pins)
    named = decode_env(text, schema=Mapping[PinName, str])
    match named if isinstance(pins, Ok) else pins:
        case Err(Malformed(message=message)):
            fix = "pin each tool of the standards on its own NAME=version line"
            return Err(Malformed(message=f"{PINS}: {message}; fix: {fix}"))
        case _:
            return pins


def standards() -> Path:
    return next(
        folder
        for folder in Path(__file__).resolve().parents
        if (folder / PINS).is_file()
    )


def read_pins(home: Path) -> Result[Pins, Malformed]:
    return decode_pins((home / PINS).read_text(encoding="utf-8"))


def probed(shell: Shell, *, argv: Sequence[str]) -> Finished:
    return shell.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=shell.folder,
            env=shell.environment,
        ),
    )


def installed(shell: Shell, *, argv: Sequence[str]) -> str | None:
    found = probed(shell, argv=argv)
    if found.status != 0:
        return None
    printed = (found.stdout + found.stderr).decode(errors="replace")
    return next(iter(printed.splitlines()), "")


def unpinned(
    shell: Shell,
    *,
    tools: Sequence[Tool],
    pins: Pins,
    home: Path,
) -> str | None:
    source = str(home / PINS)
    return next(
        (
            message
            for tool in tools
            if (
                message := mismatch(
                    tool,
                    pins=pins,
                    found=installed(shell, argv=probe(tool, pins=pins)),
                    source=source,
                )
            )
            is not None
        ),
        None,
    )


def interpreter(shell: Shell, *, pins: Pins) -> str | None:
    found = probed(
        shell,
        argv=("uv", "python", "find", "--no-project", pins.PYTHON),
    )
    path = found.stdout.decode(errors="replace").strip()
    if found.status != 0 or not path:
        return None
    return str(Path(path).resolve().parent)


def selected(pins: Pins) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict({"UV_PYTHON": pins.PYTHON})
