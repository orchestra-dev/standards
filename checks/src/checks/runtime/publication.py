lazy from pathlib import Path

import std.effect
import std.files
lazy from std.files import WriteMode


@std.effect.do
def published(
    path: Path,
    *,
    data: bytes,
    mode: WriteMode,
) -> std.effect.Steps[None, OSError]:
    yield from path.parent >> std.files.ensured_directory
    yield from data >> std.files.write(bytes, mode=mode) >> path
