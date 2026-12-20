from hashlib import sha256
from json import dumps
from pathlib import Path
from typing import Final

from checks.runtime.units import external_file
from std.collections import FrozenList
from std.result import Ok
lazy from checks.plan.declaration import Context

HYPOTHESIS_PLUGIN: Final = str(
    Path(__file__).parent
    / "hypothesis_plugin"
    / "standards_hypothesis_runner.py",
)
TEST_PLUGINS: Final = FrozenList((
    HYPOTHESIS_PLUGIN,
    str(Path(__file__).parent.parent / "pytest_recording.py"),
    str(Path(__file__).parent / "pytest_recording_data.py"),
))
CACHE_FORMAT: Final = "mutmut-3.10-coverage-2"


def coverage_context_stamp(context: Context) -> str | None:
    match context.snapshot:
        case Ok(taken):
            state = sha256(
                dumps((CACHE_FORMAT, context.project.as_posix())).encode()
            )
            for plugin in TEST_PLUGINS:
                state.update(external_file(Path(plugin)).encode())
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
