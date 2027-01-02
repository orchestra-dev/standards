from pathlib import PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from standards_python.rules import banned, std_api

SUPPORTED: Final = banned.RuleScope(provided=FrozenOrderedSet(std_api.BLOCKING))
SOURCE: Final = PurePosixPath("src/app/shell/files.py")
HEADER: Final = """\
from pathlib import Path as Local
from os.path import ALLOW_MISSING as missing
import os as operating

def work(path: Local, choice):
    return """


def message(
    expression: str,
    *,
    policy: banned.RuleScope = banned.FULL_PROJECT,
    header: str = HEADER,
) -> str:
    outcome = banned.run(
        FrozenList(),
        sources=FrozenOrderedDict.of({SOURCE: header + expression + "\n"}),
        exceptions=load(""),
        standard=FrozenList(),
        scope=policy,
    )
    return "\n".join(
        finding.message
        for finding in outcome.findings
        if finding.rule == "direct-io"
    )


@pytest.mark.parametrize(
    "argument", FrozenList("", "False", "missing_ok=False")
)
def test_mandatory_removal_propagates_absence(argument: str) -> None:
    note = message(f"path.unlink({argument})")
    assert "path >> unlinked" in note
    assert "FileNotFoundError" not in note
    assert "missing_ok" not in note


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        "path.unlink(True)",
        "path.unlink(missing_ok=True)",
        "Local('report').unlink(missing_ok=True)",
    ),
)
def test_only_optional_removal_recovers_from_a_missing_file(
    expression: str,
) -> None:
    note = message(expression)
    assert "(path >> unlinked).on(FileNotFoundError) | Ok(None)" in note
    assert "removal alone" in note
    assert "missing executable" in note
    assert "exists()" not in note


@pytest.mark.parametrize(
    "argument", FrozenList("choice", "missing_ok=choice", "*args", "**opts")
)
def test_optional_removal_can_be_chosen_by_the_caller(argument: str) -> None:
    note = message(f"path.unlink({argument})")
    assert "if missing_ok else" in note
    assert "FileNotFoundError" in note


@pytest.mark.parametrize("argument", FrozenList("", "False", "strict=False"))
def test_best_effort_and_future_outputs_differ(argument: str) -> None:
    expression = f"path.resolve({argument})"
    before = message(expression)
    assert "best-effort" in before
    assert "blocking.call" not in before
    after = message(expression, policy=SUPPORTED)
    assert "path >> resolved_path" in after
    assert "blocking.call(path.resolve, catching=OSError)" in after
    assert "loops" in after


@pytest.mark.parametrize("argument", FrozenList("True", "strict=True"))
def test_required_inputs_keep_the_missing_path_failure(argument: str) -> None:
    expression = f"path.resolve({argument})"
    before = message(expression)
    assert "strict=True" in before
    assert "blocking.call" not in before
    assert ">> resolved_path" not in before
    after = message(expression, policy=SUPPORTED)
    assert (
        "path >> blocking.step(catching=OSError)(Path.resolve)(strict=True)"
        in after
    )
    assert ">> resolved_path" not in after


@pytest.mark.parametrize(
    "argument", FrozenList("missing", "strict=operating.path.ALLOW_MISSING")
)
def test_missing_components_are_the_only_tolerated_lookup_failure(
    argument: str,
) -> None:
    note = message(f"path.resolve({argument})", policy=SUPPORTED)
    assert "path >> resolved_path" in note
    assert "dependencies >> resolved_path ^ FrozenList" in note
    assert "blocking.call" not in note


@pytest.mark.parametrize(
    "argument", FrozenList("choice", "strict=choice", "*args", "**opts")
)
def test_resolution_with_a_dynamic_choice_keeps_the_argument(
    argument: str,
) -> None:
    note = message(f"path.resolve({argument})", policy=SUPPORTED)
    assert "strict=strict" in note
    assert "caller" in note


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        "path >> resolved_path",
        "(path >> unlinked).on(FileNotFoundError) | Ok(None)",
        "other.resolve(strict=True)",
        "other.unlink(missing_ok=True)",
        "path >> blocking.step(catching=OSError)(Path.resolve)(strict=True)",
    ),
)
def test_lookalikes_and_composed_operations_pass(expression: str) -> None:
    assert not message(expression)
    assert not message(
        "path.resolve(True)", header=HEADER.replace("path: Local", "path")
    )


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        "path.mkdir(parents=True, exist_ok=True)",
        "path.mkdir(exist_ok=True, parents=True)",
        "path.mkdir(mode=0o777, parents=True, exist_ok=True)",
        "path.mkdir(0o777, exist_ok=True, parents=True)",
        "path.mkdir(0o777, True, exist_ok=True)",
        "path.mkdir(0o777, True, True)",
        "Local('cache').parent.mkdir(exist_ok=True, parents=True)",
        "Local.mkdir(path, 0o777, True, True)",
    ),
)
def test_recursive_default_creation_can_prepare_a_parent(
    expression: str,
) -> None:
    note = message(expression)
    assert "folder >> ensured_directory" in note
    assert "target.parent >> ensured_directory" in note
    assert "prepare_parent >> locked[guard](replace)" in note
    assert "existing parent" in note


@pytest.mark.parametrize(
    "arguments",
    FrozenList(
        "",
        "parents=True",
        "mode=0o700, exist_ok=True",
        "mode=0o700, parents=True, exist_ok=True",
        "0o700, True, True",
        "0o777, True, False",
        "0o777, False, False",
        "exist_ok=choice",
        "mode=mode, parents=True, exist_ok=True",
        "exist_ok=True, parents=choice",
        "parents=True, exist_ok=choice",
        "0o777, *args, exist_ok=True",
        "0o777, True, True, **options",
        "parents=True, exist_ok=True, **options",
        "parents=True, exist_ok=True, policy=choice",
    ),
)
def test_directory_ownership_and_creation_policy_are_preserved(
    arguments: str,
) -> None:
    note = message(f"path.mkdir({arguments})")
    assert "ensured_directory" not in note
    assert "ensured_child" not in note
    assert "mode" in note
    assert "existing" in note
    assert "ancestor" in note
    assert "root" in note


@pytest.mark.parametrize(
    "arguments",
    FrozenList(
        "exist_ok=True",
        "parents=False, exist_ok=True",
        "mode=0o777, exist_ok=True",
        "0o777, False, True",
        "0o777, exist_ok=True",
    ),
)
def test_creation_inside_an_existing_parent_uses_the_child_step(
    arguments: str,
) -> None:
    note = message(f"path.mkdir({arguments})")
    assert "folder >> ensured_child" in note
    assert "ensured_directory" not in note


def test_directory_lookalikes_and_existing_steps_do_not_report() -> None:
    assert not message("other.mkdir(parents=True, exist_ok=True)")
    assert not message("path >> ensured_directory")
    assert not message("path >> ensured_child")
    assert not message("prepare_parent >> locked[guard](replace)")


def test_path_methods_can_take_the_receiver_explicitly() -> None:
    assert "removal alone" in message("Local.unlink(path, True)")
    assert "strict=True" in message("Local.resolve(path, strict=True)")
    assert "best-effort" in message("Local.resolve(path)")
