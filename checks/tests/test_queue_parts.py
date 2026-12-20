from pathlib import Path

import pygit2
import pytest
from librarian.core.holds import Commit
from librarian.core.keys import Key
from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    plan_json,
)
from std.collections import FrozenList

from checks.runtime import queue_evidence


def test_every_part_must_supply_a_pass_at_the_queue_commit(
    tmp_path: Path,
) -> None:
    repo = pygit2.init_repository(tmp_path)
    commit = Commit("a" * 40)
    key = Key("c" * 64)
    plan = OutcomePlan(commit=commit, keys=FrozenList((key,)))
    missing = tmp_path / "part.json"
    with pytest.raises(FileNotFoundError):
        _ = queue_evidence.part_keys((missing,), commit=commit)
    _ = missing.write_text(plan_json(plan))
    with pytest.raises(ValueError, match="different commit"):
        _ = queue_evidence.part_keys((missing,), commit="9" * 40)
    with pytest.raises(ValueError, match="unambiguous"):
        _ = queue_evidence.confirmed(repo, commit=commit, keys=(key,))
