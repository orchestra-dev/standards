from pathlib import Path

import pygit2
import pytest
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.core.outcomes import Evidence, Observed, Passed
from librarian.shell.outcome_plan import (
    OutcomePlan,
    Revision,
    UnitAddress,
    plan_json,
)
from librarian.shell.results import private_outcomes
from std.collections import FrozenList, FrozenOrderedDict

from checks.runtime import queue_evidence


def test_every_part_must_supply_a_pass_at_the_queue_commit(
    tmp_path: Path,
) -> None:
    repo = pygit2.init_repository(tmp_path)
    commit = Commit("a" * 40)
    key = Key("c" * 64)
    plan = OutcomePlan(
        commit=Revision(commit), keys=FrozenList(UnitAddress(key))
    )
    missing = tmp_path / "part.json"
    with pytest.raises(FileNotFoundError):
        _ = queue_evidence.part_keys((missing,), commit=commit)
    _ = missing.write_text(plan_json(plan))
    with pytest.raises(ValueError, match="different commit"):
        _ = queue_evidence.part_keys((missing,), commit="9" * 40)
    queue = private_outcomes(repo, name="queue")
    with pytest.raises(ValueError, match="unambiguous"):
        _ = queue_evidence.confirmed(queue, commit=commit, keys=(key,))
    passed = Observed(
        commit=commit, outcome=Passed(), evidence=Evidence.PYTEST_READS
    )
    queue.put(FrozenOrderedDict((key, passed)))
    assert queue_evidence.confirmed(
        queue, commit=commit, keys=(key,)
    ) == FrozenOrderedDict((key, Evidence.PYTEST_READS))
    other = private_outcomes(repo, name="another")
    with pytest.raises(ValueError, match="unambiguous"):
        _ = queue_evidence.confirmed(other, commit=commit, keys=(key,))
