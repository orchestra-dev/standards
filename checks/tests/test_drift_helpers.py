from pathlib import PurePosixPath
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict

from checks.base.exceptions import EXCEPTION_DOCUMENT, Issue
from checks.base.schema import Wanted
from checks.rules.repository.drift import (
    Snapshot,
    ceilings,
    extra,
    hidden_settings,
    intensity,
    missing,
    recorded,
    refusal,
)

PROJECT: Final = PurePosixPath("p.toml")
FIX: Final = ", or, if it can't apply, a `drift:{}` exception with its reason"


def drifted(path: PurePosixPath, rule: str, problem: str, fix: str) -> Issue:
    return Issue(
        location=path.as_posix(),
        message=f"{problem}; fix: {fix}{FIX.format(rule)}",
        rule=f"drift:{rule}",
    )


def test_extra_names_each_item_the_standard_lacks() -> None:
    assert FrozenList.of(
        extra(PROJECT, key="select", project=("A", "B"), standard=("A",)),
    ) == (
        drifted(
            PROJECT,
            "select:B",
            "select adds `B`",
            "remove `B` from select",
        ),
    )


def test_hidden_settings_names_each_set_key_that_hides_code() -> None:
    settings = (("exclude", FrozenList("x")), ("ignore", FrozenList()))
    assert FrozenList.of(
        hidden_settings(PROJECT, prefix="lint", settings=settings),
    ) == (
        drifted(
            PROJECT,
            "lint.exclude",
            "lint.exclude hides code from checks",
            "remove lint.exclude",
        ),
    )


def test_intensity_names_each_setting_below_the_standard() -> None:
    found = intensity(
        PROJECT,
        key="profile",
        setting="max_examples",
        standard=FrozenOrderedDict.of({"ci": 100, "dev": 10}),
        project=FrozenOrderedDict.of({"ci": 99, "dev": 10}),
    )
    assert FrozenList.of(found) == (
        drifted(
            PROJECT,
            "profile.ci",
            "profile `ci` runs fewer than 100 cases",
            "set its max_examples to at least 100",
        ),
    )


def test_ceilings_name_each_limit_above_the_standard() -> None:
    found = ceilings(
        PROJECT,
        prefix="lint",
        standard=FrozenOrderedDict.of({"max-a": 20, "max-b": 5, "max-c": 3}),
        project=FrozenOrderedDict.of({"max-a": 21, "max-b": 5}),
    )
    assert FrozenList.of(found) == (
        drifted(
            PROJECT,
            "lint.max-a",
            "lint.max-a is above 20",
            "set it to at most 20",
        ),
    )


def test_missing_names_each_item_the_project_lacks() -> None:
    assert FrozenList.of(
        missing(PROJECT, key="select", standard=("A", "B"), project=("B",)),
    ) == (
        drifted(PROJECT, "select:A", "select lacks `A`", "add `A` to select"),
    )


def test_a_refusal_names_its_fix_and_no_rule() -> None:
    assert refusal(PROJECT, problem="bad", fix="fix it") == Issue(
        location="p.toml",
        message="bad; fix: fix it",
    )


def test_recorded_reads_the_record_of_a_present_source() -> None:
    record = object()
    snapshot = Snapshot(
        files=FrozenList(),
        project=FrozenOrderedDict(),
        standards=FrozenOrderedDict(),
        resolved=FrozenOrderedDict(),
        records=FrozenOrderedDict.of({
            Wanted(schema=EXCEPTION_DOCUMENT, text="text"): record,
        }),
    )
    assert (
        recorded(snapshot, schema=EXCEPTION_DOCUMENT, source="text") is record
    )
    assert recorded(snapshot, schema=EXCEPTION_DOCUMENT, source=None) is None
