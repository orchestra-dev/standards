from standards_testkit.helpers import PINS
from standards_testkit.recordings import stale
from std.collections import FrozenList

from tests.cases import RECORDED
from tests.record.program import COMMAND


def test_each_typescript_recording_names_the_pinned_tool_versions() -> None:
    versions = PINS
    assert FrozenList(stale(RECORDED, versions=versions, command=COMMAND)) == ()
