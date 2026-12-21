import pytest
from librarian.core import verification
from librarian.core.verification import ScopeName
from std.collections import FrozenList

from checks.runtime.units import refused


@pytest.mark.parametrize(
    "cause",
    FrozenList(("librarian returned no key", "checker:absent names no symbol")),
)
def test_a_unit_without_a_key_reports_the_cause(cause: str) -> None:
    problem = verification.Refusal(
        check="python lint", scope=ScopeName("."), reason=cause
    )
    assert refused(problem) == (
        f"python lint [.]: {cause};"
        " fix: correct the inputs and refresh librarian"
    )
