import pytest
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok
lazy from checks.base.pins import PinName

from standards_testkit.catalogued import Recorded
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, ok, pinned
from standards_testkit.recorded import (
    Recording,
    encoded,
    named,
    recording_of,
    untouched,
)
from standards_testkit.recordings import decoded


def test_a_recording_round_trips_through_its_declared_schema() -> None:
    recording = Recording(
        tools=FrozenOrderedDict.of({"RUFF": "2", "OXLINT": "1"}),
        outputs=FrozenOrderedDict.of({
            "ruff.json": Recorded(status=1, text="{}")
        }),
    )

    text = ok(encoded(recording))
    assert decoded(text) == recording


def test_a_word_is_named_by_the_file_after_its_option() -> None:
    assert FrozenList(named(("--out=report.json", "/l/knip.json", 3))) == (
        "report.json",
        "knip.json",
    )


def test_a_recording_pins_the_tools_of_its_logged_outputs() -> None:
    versions = pinned(FrozenOrderedDict.of({"RUFF": "0.9"}))
    recording = recording_of(
        FrozenOrderedDict.of({"ruff.json": "a", "extra.log": "b"}),
        statuses=FrozenOrderedDict.of({"ruff.json": 1, "extra.log": 0}),
        outputs=FrozenOrderedDict[str, tuple[PinName, ...]]((
            ("ruff.json", ("RUFF", "VULTURE")),
            ("absent.json", ("OXLINT",)),
        )),
        versions=versions,
    )

    assert recording == Ok(
        Recording(
            tools=FrozenOrderedDict.of({
                "RUFF": "0.9",
                "VULTURE": PINS.VULTURE,
            }),
            outputs=FrozenOrderedDict.of({
                "ruff.json": Recorded(status=1, text="a"),
                "extra.log": Recorded(status=0, text="b"),
            }),
        ),
    )


def test_an_output_no_command_wrote_has_no_recording() -> None:
    recording = recording_of(
        FrozenOrderedDict.of({"ruff.json": "a", "extra.log": "b"}),
        statuses=FrozenOrderedDict.of({"ruff.json": 1}),
        outputs=FrozenOrderedDict[str, tuple[PinName, ...]]((
            ("ruff.json", ("RUFF",)),
        )),
        versions=PINS,
    )

    assert isinstance(recording, Err)
    assert recording.error.message.startswith("extra.log: ")
    assert_names_the_fix(recording.error.message)


def test_changed_files_are_listed_in_the_failure() -> None:
    untouched(FrozenList())

    with pytest.raises(RuntimeError, match=r"^the run changed the files a, b$"):
        untouched(FrozenList(("a", "b")))
