from hashlib import sha256
from json import dumps
from typing import Final

from std.result import Ok
lazy from checks.plan.declaration import Context

CACHE_FORMAT: Final = "mutmut-3.10-coverage-1"


def coverage_context_stamp(context: Context) -> str | None:
    match context.snapshot:
        case Ok(taken):
            state = sha256(dumps((CACHE_FORMAT, context.project)).encode())
            for entry in taken.worktree:
                state.update(
                    dumps((
                        entry.path.as_posix(),
                        entry.blob,
                        entry.mode,
                    )).encode()
                )
            for name, value in sorted(context.environment.items()):
                if name != "TMPDIR":
                    state.update(dumps((name, value)).encode())
            return state.hexdigest()
        case _:
            return None
