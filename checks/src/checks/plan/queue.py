from typing import Final, final

from std.record import error

MAIN: Final = "refs/heads/main"


SHA: Final = r"[0-9a-f]{40}"


@final
@error
class ResolutionError(Exception):
    message: str


@final
@error
class CommandError(Exception):
    command: str
