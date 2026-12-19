from functools import partial
lazy from pathlib import Path

from std.effect import Effect, threaded
from std.files import write_bytes
lazy from std.files import WriteMode


def published(
    path: Path,
    *,
    data: bytes,
    mode: WriteMode,
) -> Effect[None, OSError]:
    made = threaded(
        partial(path.parent.mkdir, parents=True, exist_ok=True),
        catching=OSError,
    )
    return made >> write_bytes(path, data, mode=mode)
