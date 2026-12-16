import pytest
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok
lazy from checks.base.pins import PinName

from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, pinned
from standards_testkit.recorded import (
    Output,
    Recording,
    encoded,
    named,
    recording_of,
    untouched,
)


def test_a_recording_is_encoded_as_sorted_indented_json() -> None:
    recording = Recording(
        tools=FrozenOrderedDict.of({"RUFF": "2", "OXLINT": "1"}),
        outputs=FrozenOrderedDict.of({
            "ruff.json": Output(status=1, text="{}")
        }),
    )

    assert encoded(recording) == (
        "{\n"
        '  "outputs": {\n'
        '    "ruff.json": {\n'
        '      "status": 1,\n'
        '      "text": "{}"\n'
        "    }\n"
        "  },\n"
        '  "tools": {\n'
        '    "OXLINT": "1",\n'
        '    "RUFF": "2"\n'
        "  }\n"
        "}\n"
    )


def test_a_word_is_named_by_the_file_after_its_option() -> None:
    assert FrozenList(named(("--out=report.json", "/l/knip.json", 3))) == (
        "report.json",
        "knip.json",
    )


def test_a_recording_pins_the_tools_of_its_logged_outputs() -> None:
    recording = recording_of(
        FrozenOrderedDict.of({"ruff.json": "a", "extra.log": "b"}),
        statuses=FrozenOrderedDict.of({"ruff.json": 1, "extra.log": 0}),
        outputs=FrozenOrderedDict[str, tuple[PinName, ...]]((
            ("ruff.json", ("RUFF", "VULTURE")),
            ("absent.json", ("OXLINT",)),
        )),
        versions=pinned(FrozenOrderedDict.of({"RUFF": "0.9"})),
    )

    assert recording == Ok(
        Recording(
            tools=FrozenOrderedDict.of({
                "RUFF": "0.9",
                "VULTURE": PINS.VULTURE,
            }),
            outputs=FrozenOrderedDict.of({
                "ruff.json": Output(status=1, text="a"),
                "extra.log": Output(status=0, text="b"),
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
