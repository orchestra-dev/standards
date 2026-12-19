from dataclasses import replace
from pathlib import Path
from shutil import copytree
from typing import Final, final
lazy from typing import Literal

import pytest
from standards_testkit.fakes import Told, check
from standards_testkit.runner import FakeLanguage, host, indexed, started, told
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from std.collections import OrderedMapping

from checks.plan.parts import load
from checks.plan.selection import Selection
from checks.runtime.runner import run
from checks.runtime.schemas import decode_parts

NATIVE: Final = FakeLanguage(
    declared=FrozenList((check("lint"), check("test")))
)


def test_part_reads_test_input_declarations() -> None:
    result = load(
        decode_parts("""\
[[part]]
language = "rust"
path = "."
test-env = ["MODE"]
test-files = ["ROM"]
test-trees = ["CACHE"]
"""),
        languages=FrozenList(("rust",)),
    )
    assert not result.problems
    (part,) = result.entries
    assert part.test_env == ("MODE",)
    assert part.test_file_variables == ("ROM",)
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
        languages=FrozenList(("rust",)),
    )
    assert not result.entries
    (problem,) = result.problems
    assert f"`{key}`" in problem


def exercised(
    work: Path,
    *,
    selection: Selection,
    environment: OrderedMapping[str, str],
) -> Told:
    given = started(
        work, fake=NATIVE, selection=selection, environment=environment
    )
    selected = replace(
        given,
        test_env=FrozenList(("MODE",)),
        test_file_variables=FrozenList(("ROM",)),
        test_trees=FrozenList(("CACHE",)),
    )
    return told(work, status=run(selected, host=host(work)))


@final
@record
class Fixtures:
    mode: str
    rom: Path
    cache: Path

    def environment(
        self,
        *,
        mode: str | None = None,
    ) -> FrozenOrderedDict[str, str]:
        return FrozenOrderedDict.of({
            "MODE": mode if mode is not None else self.mode,
            "ROM": str(self.rom),
            "CACHE": str(self.cache),
        })


@pytest.fixture
def fixtures(tmp_path: Path) -> Fixtures:
    rom = tmp_path / "input.bin"
    assert rom.write_bytes(b"rom") == 3
    cache = tmp_path / "cache"
    (cache / "child").mkdir(parents=True)
    assert (cache / "child" / "fixture").write_bytes(b"sample") == 6
    return Fixtures(mode="alpha", rom=rom, cache=cache)


def test_equivalent_mounts_reuse_test_pass(
    tmp_path: Path,
    fixtures: Fixtures,
) -> None:
    work = indexed(tmp_path / "work")
    first = exercised(
        work,
        selection=Selection(mode="run"),
        environment=fixtures.environment(),
    )
    assert first.status == 0
    (baseline,) = first.of("test")
    alias = tmp_path / "alias.bin"
    assert alias.write_bytes(b"rom") == 3
    copied = copytree(fixtures.cache, tmp_path / "copied-cache")
    mounted = tmp_path / "mounted-cache"
    mounted.symlink_to(copied, target_is_directory=True)
    same = exercised(
        work,
        selection=Selection(mode="verify"),
        environment=fixtures.environment()
        | FrozenOrderedDict.of({
            "ROM": str(alias),
            "CACHE": str(mounted),
            "OTHER": "ignored",
        }),
    )
    assert same.status == 0
    assert FrozenList(same.of("test")) == (
        replace(baseline, status="recorded", logged=None),
    )


@pytest.mark.parametrize("input_name", FrozenList(("MODE", "ROM", "CACHE")))
def test_external_input_changes_only_the_test_key(
    tmp_path: Path,
    fixtures: Fixtures,
    input_name: Literal["MODE", "ROM", "CACHE"],
) -> None:
    work = indexed(tmp_path / "work")
    first = exercised(
        work,
        selection=Selection(mode="run"),
        environment=fixtures.environment(),
    )
    assert first.status == 0
    (baseline,) = first.of("test")
    (lint,) = first.of("lint")
    if input_name == "ROM":
        _ = fixtures.rom.write_bytes(b"changed")
    elif input_name == "CACHE":
        child = fixtures.cache / "child"
        _ = (child / "fixture").rename(child / "new-name")
    changed = exercised(
        work,
        selection=Selection(mode="run"),
        environment=fixtures.environment(
            mode="beta" if input_name == "MODE" else None
        ),
    )
    (new_test,) = changed.of("test")
    assert new_test.status == "passed"
    assert new_test.key != baseline.key
    assert FrozenList(changed.of("lint")) == (
        replace(lint, status="recorded", logged=None),
    )


def test_run_and_verify_require_inputs_before_lookup(
    tmp_path: Path,
    fixtures: Fixtures,
) -> None:
    work = indexed(tmp_path / "work")
    assert (
        exercised(
            work,
            selection=Selection(mode="run"),
            environment=fixtures.environment(),
        ).status
        == 0
    )

    for selection in (Selection(mode="run"), Selection(mode="verify")):
        missing = exercised(
            work,
            selection=selection,
            environment=FrozenOrderedDict(
                (name, value)
                for name, value in fixtures.environment().items()
                if name != "MODE"
            ),
        )
        assert missing.status == 2
        assert not missing.checks
        assert "`MODE`" in missing.stderr
        assert fixtures.mode not in missing.stderr

    lint = exercised(
        work,
        selection=Selection(mode="verify", checks=FrozenList(("lint",))),
        environment=FrozenOrderedDict(),
    )
    assert lint.status == 0


@pytest.mark.parametrize("input_name", FrozenList(("ROM", "CACHE")))
def test_path_diagnostics_name_the_variable_without_its_value(
    tmp_path: Path,
    fixtures: Fixtures,
    input_name: Literal["ROM", "CACHE"],
) -> None:
    work = indexed(tmp_path / "work")
    assert (
        exercised(
            work,
            selection=Selection(mode="run"),
            environment=fixtures.environment(),
        ).status
        == 0
    )
    path = fixtures.rom if input_name == "ROM" else fixtures.cache
    if input_name == "ROM":
        path.unlink()
    else:
        (path / "link").symlink_to(fixtures.rom)
    refused = exercised(
        work,
        selection=Selection(mode="verify"),
        environment=fixtures.environment(),
    )
    assert refused.status == 2
    assert f"`{input_name}`" in refused.stderr
    assert str(path) not in refused.stderr
