from dataclasses import replace
from pathlib import Path
from shutil import copytree
from typing import Final, final
lazy from typing import Literal

import pytest
from librarian.shell.interfaces.digests import DirectoryReads
from standards_testkit.fakes import Told, check
from standards_testkit.runner import FakeLanguage, host, indexed, started, told
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.result import raised
lazy from std.collections import OrderedMapping

from checks.plan.selection import Selection
from checks.runtime import keying
from checks.runtime.runner import run

NATIVE: Final = FakeLanguage(
    declared=FrozenList((check("lint"), check("test")))
)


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
    status = run(selected, host=host(work))
    return told(work, status=status)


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


def test_declared_trees_recheck_contents_and_root_aliases_in_one_run(
    tmp_path: Path,
    fixtures: Fixtures,
) -> None:
    alias = tmp_path / "mounted"
    alias.symlink_to(fixtures.cache, target_is_directory=True)
    marker = tmp_path / "command"
    marker.mkdir()
    reads = DirectoryReads(marker)

    def digest() -> str | None:
        return raised(keying.digest_at(alias, kind="tree", reads=reads))

    first = digest()
    assert first is not None
    assert digest() == first
    alternate = tmp_path / "other"
    _ = copytree(fixtures.cache, alternate)
    file = fixtures.cache / "child/fixture"
    _ = file.write_bytes(b"edited")
    assert digest() != first
    alias.unlink()
    alias.symlink_to(alternate, target_is_directory=True)
    assert digest() == first
    (alternate / "child/link").symlink_to(file)
    assert digest() is None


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
