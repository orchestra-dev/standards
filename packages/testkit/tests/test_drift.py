from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from checks.base.exceptions import Issue
from checks.base.schema import EMPTY_MAPPING, JSON_TABLE, Wanted
from checks.runtime.schemas import DECODERS
from std.collections import FrozenOrderedDict
from std.result import Ok
lazy from checks.rules.repository.drift import Snapshot

from standards_testkit.drift import Drift, issues, refused
from standards_testkit.snapshots import Snapshots

FIRST: Final = '{"a": 1}'
SECOND: Final = '{"b": 2}'


def wanted(snapshot: Snapshot) -> Iterator[Wanted]:
    yield Wanted(schema=JSON_TABLE, text=snapshot.project.get("a.json", ""))
    if snapshot.records:
        yield Wanted(schema=JSON_TABLE, text=SECOND)


def test_a_drifted_snapshot_holds_its_files_and_their_staged_records() -> None:
    found = Snapshots(decoders=DECODERS, want=wanted)(
        FrozenOrderedDict.of({"a.json": FIRST}),
        FrozenOrderedDict.of({"std.toml": "x"}),
    )
    assert found.files == (PurePosixPath("a.json"),)
    assert found.project == FrozenOrderedDict.of({"a.json": FIRST})
    assert found.standards == FrozenOrderedDict.of({"std.toml": "x"})
    assert found.resolved == EMPTY_MAPPING
    assert found.records == FrozenOrderedDict.of({
        Wanted(schema=JSON_TABLE, text=FIRST): Ok(
            FrozenOrderedDict.of({"a": 1})
        ),
        Wanted(schema=JSON_TABLE, text=SECOND): Ok(
            FrozenOrderedDict.of({"b": 2})
        ),
    })


def test_a_drifted_snapshot_may_list_more_files_and_resolve_some() -> None:
    snapshot = Snapshots(decoders=DECODERS, want=wanted)
    found = snapshot(
        FrozenOrderedDict.of({"a.json": FIRST}),
        FrozenOrderedDict[str, str](),
        ("a.json", "b.txt"),
        FrozenOrderedDict.of({"b": "c"}),
    )
    assert found.files == (PurePosixPath("a.json"), PurePosixPath("b.txt"))
    assert found.resolved == FrozenOrderedDict.of({"b": "c"})


def test_a_drift_issue_names_its_key_and_the_exception_it_allows() -> None:
    assert issues(
        Drift(PurePosixPath("a.toml"), "tool.x", "x is off; fix: turn it on"),
    ) == (
        Issue(
            location="a.toml",
            message=(
                "x is off; fix: turn it on, or, if it can't apply, a"
                " `drift:tool.x` exception with its reason"
            ),
            rule="drift:tool.x",
        ),
    )


def test_a_refusal_is_the_issue_it_names() -> None:
    assert refused(("a.py", "no; fix: yes")) == (
        Issue(location="a.py", message="no; fix: yes"),
    )


def test_drift_issues_must_name_the_fix() -> None:
    with pytest.raises(AssertionError):
        _ = issues(Drift(PurePosixPath("a.toml"), "tool.x", "x is off"))
    with pytest.raises(AssertionError):
        _ = refused(("a.py", "no"))
