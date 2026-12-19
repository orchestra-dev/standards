from hashlib import sha256
from json import dumps
from pathlib import Path
from typing import Final

from checks.runtime.units import external_file
from std.result import Ok
lazy from checks.plan.declaration import Context

HYPOTHESIS_PLUGIN: Final = str(
    Path(__file__).parent
    / "hypothesis_plugin"
    / "standards_hypothesis_runner.py",
)
CACHE_FORMAT: Final = "mutmut-3.10-coverage-2"


def coverage_context_stamp(context: Context) -> str | None:
    match context.snapshot:
        case Ok(taken):
            state = sha256(
                dumps((CACHE_FORMAT, context.project.as_posix())).encode()
            )
            state.update(external_file(Path(HYPOTHESIS_PLUGIN)).encode())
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
