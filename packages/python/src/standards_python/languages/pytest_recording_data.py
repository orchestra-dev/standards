from typing import Final, final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record

RECORDING_OUTPUT: Final = "STANDARDS_PYTEST_RECORDING"
RECORDING_CHECKOUT: Final = "STANDARDS_PYTEST_CHECKOUT"
RECORDING_TREE: Final = "STANDARDS_PYTEST_TREE"
RECORDING_VERSION: Final = 1


@final
@record
class TestRecording:
    version: int
    profile: str | None
    cases: FrozenOrderedDict[str, FrozenList[str]]
