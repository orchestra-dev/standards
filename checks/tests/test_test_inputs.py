from dataclasses import replace
from pathlib import Path
from shutil import copytree
from typing import Final
lazy from collections.abc import Mapping

import pytest
from standards_testkit.fakes import Told, check
from standards_testkit.runner import FakeLanguage, host, indexed, started, told
from std.collections import FrozenList

from checks.plan.parts import load
from checks.plan.selection import Selection
from checks.runtime.runner import run
from checks.runtime.schemas import decode_parts

NATIVE: Final = FakeLanguage(
    declared=FrozenList((check("lint"), check("test")))
)


def test_part_reads_test_input_declarations() -> None:
    result = load(
        decode_parts(
            '[[part]]\nlanguage = "rust"\npath = "."\n'
            'test-env = ["MODE"]\ntest-files = ["ROM"]\ntest-trees = ["CACHE"]'
        ),
        languages=("rust",),
    )
    assert not result.problems
    (part,) = result.entries
    assert part.test_env == ("MODE",)
    assert part.test_files == ("ROM",)
    assert part.test_trees == ("CACHE",)


@pytest.mark.parametrize(
    "key", FrozenList(("test-env", "test-files", "test-trees"))
)
@pytest.mark.parametrize("value", FrozenList(('"MODE"', '["BAD-NAME"]', "[0]")))
def test_part_rejects_invalid_test_input_names(key: str, value: str) -> None:
    result = load(
        decode_parts(
            f'[[part]]\nlanguage = "rust"\npath = "."\n{key} = {value}'
        ),
        languages=("rust",),
    )
    assert not result.entries
    (problem,) = result.problems
    assert f"`{key}`" in problem


def exercised(
    work: Path, *, selection: Selection, environment: Mapping[str, str]
) -> Told:
    given = started(
        work, fake=NATIVE, selection=selection, environment=environment
    )
    selected = replace(
        given,
        test_env=FrozenList(("MODE",)),
        test_files=FrozenList(("ROM",)),
        test_trees=FrozenList(("CACHE",)),
    )
    return told(work, status=run(selected, host=host(work)))


@pytest.fixture
def fixture_env(tmp_path: Path) -> Mapping[str, str]:
    rom = tmp_path / "input.bin"
    assert rom.write_bytes(b"rom") == 3
    cache = tmp_path / "cache"
    (cache / "child").mkdir(parents=True)
    assert (cache / "child" / "fixture").write_bytes(b"sample") == 6
    return {"MODE": "alpha", "ROM": str(rom), "CACHE": str(cache)}


def test_equivalent_mounts_reuse_test_pass(
    tmp_path: Path, fixture_env: Mapping[str, str]
) -> None:
    work = indexed(tmp_path / "work")
    first = exercised(
        work, selection=Selection(mode="run"), environment=fixture_env
    )
    assert first.status == 0
    (baseline,) = first.of("test")
    alias = tmp_path / "alias.bin"
    assert alias.write_bytes(b"rom") == 3
    copied = copytree(fixture_env["CACHE"], tmp_path / "copied-cache")
    mounted = tmp_path / "mounted-cache"
    mounted.symlink_to(copied, target_is_directory=True)
    same = exercised(
        work,
        selection=Selection(mode="verify"),
        environment={
            **fixture_env,
            "ROM": str(alias),
            "CACHE": str(mounted),
            "OTHER": "ignored",
        },
    )
    assert same.status == 0
    assert same.of("test") == (
        replace(baseline, status="recorded", logged=None),
    )


@pytest.mark.parametrize("input_name", FrozenList(("MODE", "ROM", "CACHE")))
def test_external_input_changes_only_the_test_key(
    tmp_path: Path, fixture_env: Mapping[str, str], input_name: str
) -> None:
    work = indexed(tmp_path / "work")
    first = exercised(
        work, selection=Selection(mode="run"), environment=fixture_env
    )
    assert first.status == 0
    (baseline,) = first.of("test")
    (lint,) = first.of("lint")
    environment = (
        {**fixture_env, "MODE": "beta"} if input_name == "MODE" else fixture_env
    )
    match input_name:
        case "ROM":
            _ = Path(environment["ROM"]).write_bytes(b"changed")
        case "CACHE":
            child = Path(environment["CACHE"], "child")
            _ = (child / "fixture").rename(child / "new-name")
    changed = exercised(
        work, selection=Selection(mode="run"), environment=environment
    )
    (new_test,) = changed.of("test")
    assert new_test.status == "passed"
    assert new_test.key != baseline.key
    assert changed.of("lint") == (
        replace(lint, status="recorded", logged=None),
    )


def test_run_and_verify_require_inputs_before_lookup(
    tmp_path: Path, fixture_env: Mapping[str, str]
) -> None:
    work = indexed(tmp_path / "work")
    assert (
        exercised(
            work, selection=Selection(mode="run"), environment=fixture_env
        ).status
        == 0
    )

    for selection in (Selection(mode="run"), Selection(mode="verify")):
        missing = exercised(
            work,
            selection=selection,
            environment={
                name: value
                for name, value in fixture_env.items()
                if name != "MODE"
            },
        )
        assert missing.status == 2
        assert not missing.checks
        assert "`MODE`" in missing.stderr
        assert fixture_env["MODE"] not in missing.stderr

    lint = exercised(
        work,
        selection=Selection(mode="verify", checks=FrozenList(("lint",))),
        environment={},
    )
    assert lint.status == 0


@pytest.mark.parametrize("input_name", FrozenList(("ROM", "CACHE")))
def test_path_diagnostics_name_the_variable_without_its_value(
    tmp_path: Path, fixture_env: Mapping[str, str], input_name: str
) -> None:
    work = indexed(tmp_path / "work")
    assert (
        exercised(
            work, selection=Selection(mode="run"), environment=fixture_env
        ).status
        == 0
    )
    match input_name:
        case "ROM":
            Path(fixture_env["ROM"]).unlink()
        case "CACHE":
            Path(fixture_env["CACHE"], "link").symlink_to(fixture_env["ROM"])
    refused = exercised(
        work, selection=Selection(mode="verify"), environment=fixture_env
    )
    assert refused.status == 2
    assert f"`{input_name}`" in refused.stderr
    assert fixture_env[input_name] not in refused.stderr
