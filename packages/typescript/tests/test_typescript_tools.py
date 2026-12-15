from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Final, TypedDict, final
lazy from collections.abc import Mapping

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Failed, Reason, Skipped, Verdict
from checks.cli import checked
from checks.plan.declaration import Context, Finished, Invocation
from checks.plan.parts import Part
from checks.plan.selection import Selection
from checks.plan.tools import CachePlatform, cache_parts
from checks.runtime.cache import cache_root
from checks.runtime.pins import read_pins
from standards_testkit import shells
from standards_testkit.fixes import assert_names_the_fix
from standards_testkit.helpers import PINS, STANDARDS, decode_json, ok, pinned
from standards_testkit.runner import appended
from standards_testkit.shells import CALLS, calls
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
from std.schema import JsonValue

from standards_typescript.languages.typescript import (
    LOCK,
    MANIFEST,
    TOOLS,
    LockedPackage,
    ToolsLock,
    installed_tools,
    lock_of,
    tools_folder,
    unlocked,
)
from standards_typescript.rules.tool_lock import LOCKED, Lock, lock_mismatch

OXFMT: Final = PINS.OXFMT
KNIP: Final = PINS.KNIP
SOURCE: Final = STANDARDS / TOOLS


@final
@record
class Npm:
    status: int = 0
    raced: Path | None = None

    def run(self, record: Path, invocation: Invocation) -> Finished:
        _, *argv = invocation.argv
        appended(f"{' '.join(argv)}\n", path=record)
        _, _, prefix, *_ = argv
        for folder in (Path(prefix), *filter(None, (self.raced,))):
            (folder / "node_modules").mkdir(parents=True, exist_ok=True)
        return Finished(
            status=self.status,
            stdout=f"npm said {self.status}\n".encode(),
        )

    def at(self, home: Path, cache: Path, *missing: str) -> Context:
        found = shells.context(
            cache.parent,
            tools=shells.faked(
                partial(self.run, cache.parent / CALLS),
                *missing,
            ),
            environment=FrozenOrderedDict.of({"XDG_CACHE_HOME": str(cache)}),
        )
        return replace(found, standards=str(home))


def real_lock() -> Lock:
    return lock_of(
        decode_json(
            (SOURCE / LOCK).read_text(encoding="utf-8"),
            schema=ToolsLock,
        ),
    )


def at_versions(declared: str, resolved: str) -> Lock:
    lock = real_lock()
    return Lock(
        declared=FrozenOrderedDict.of({**lock.declared, "oxfmt": declared}),
        resolved=FrozenOrderedDict.of({**lock.resolved, "oxfmt": resolved}),
    )


class Manifest(TypedDict, extra_items=JsonValue):
    dependencies: Mapping[str, str]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "standards"
    for name in (MANIFEST, LOCK):
        write(
            folder / TOOLS,
            files=FrozenOrderedDict.of({
                name: (SOURCE / name).read_text(encoding="utf-8"),
            }),
        )
    write(
        folder,
        files=FrozenOrderedDict.of({
            "tools.env": (STANDARDS / "tools.env").read_text(encoding="utf-8"),
        }),
    )
    return folder


def test_the_tools_lock_holds_every_tool_at_its_pin() -> None:
    assert lock_mismatch(real_lock(), pins=PINS) is None


def test_the_tools_manifest_declares_exactly_the_locked_tools() -> None:
    manifest = decode_json(
        (SOURCE / MANIFEST).read_text(encoding="utf-8"),
        schema=Manifest,
    )
    assert manifest.get("dependencies") == FrozenOrderedDict.of({
        package: PINS.version(pin) for package, pin in LOCKED.items()
    })


@pytest.mark.parametrize(
    ("declared", "resolved", "locked"),
    FrozenList((
        ("0.1.0", "0.1.0", "0.1.0"),
        ("0.1.0", OXFMT, f"0.1.0 and {OXFMT}"),
        (OXFMT, "0.2.0", f"{OXFMT} and 0.2.0"),
    )),
)
def test_a_lock_off_the_pin_names_the_package_and_both_versions(
    declared: str,
    resolved: str,
    locked: str,
) -> None:
    assert lock_mismatch(at_versions(declared, resolved), pins=PINS) == (
        f"locks oxfmt at {locked}, not OXFMT={OXFMT}"
    )


def test_a_tool_missing_from_the_lock_is_locked_at_nothing() -> None:
    real = real_lock()
    lock = Lock(
        declared=real.declared,
        resolved=FrozenOrderedDict.of({
            name: version
            for name, version in real.resolved.items()
            if name != "knip"
        }),
    )
    assert lock_mismatch(lock, pins=PINS) == (
        f"locks knip at {KNIP} and nothing, not KNIP={KNIP}"
    )


def test_a_lock_without_its_root_declares_nothing() -> None:
    first = "@cloudflare/oxlint-config"
    pin = PINS.CLOUDFLARE_OXLINT_CONFIG
    expected = f"locks {first} at nothing, not CLOUDFLARE_OXLINT_CONFIG={pin}"
    rootless = lock_of(ToolsLock(packages=EMPTY_MAPPING))
    assert lock_mismatch(rootless, pins=PINS) == expected
    bare = lock_of(
        ToolsLock(
            packages=FrozenOrderedDict.of({"": LockedPackage(version="1")})
        ),
    )
    assert lock_mismatch(bare, pins=PINS) == expected


def test_unlocked_names_the_lock_the_pins_and_the_fix(home: Path) -> None:
    pins = pinned(FrozenOrderedDict.of({"KNIP": "0.0.1"}))
    message = unlocked(str(home), pins=pins) or ""
    expected = (
        f"{home / TOOLS / LOCK} locks knip at {KNIP}, not KNIP=0.0.1"
        f" from {home / 'tools.env'}"
    )
    assert message.startswith(expected)
    assert_names_the_fix(message)
    assert unlocked(str(home), pins=PINS) is None


def test_an_unreadable_lock_is_unlocked(home: Path) -> None:
    (home / TOOLS / LOCK).unlink()
    assert str(home / TOOLS / LOCK) in (unlocked(str(home), pins=PINS) or "")
    write(home / TOOLS, files=FrozenOrderedDict.of({LOCK: "{}"}))
    assert "packages" in (unlocked(str(home), pins=PINS) or "")


def test_the_tools_install_once_into_the_folder_of_the_lock_hash(
    home: Path,
    tmp_path: Path,
) -> None:
    npm = Npm()
    given = npm.at(home, tmp_path / "cache")
    digest = sha256((home / TOOLS / LOCK).read_bytes()).hexdigest()[:16]
    folder = tmp_path / "cache" / "standards" / "typescript-tools" / digest
    assert tools_folder(given) == folder
    log = tmp_path / "npm.log"
    assert installed_tools(given, log=str(log)) == folder
    assert installed_tools(given, log=str(log)) == folder
    (call,) = calls(tmp_path / "cache")
    _, _, prefix, *_ = call.split()
    assert call == f"ci --prefix {prefix} --no-audit --no-fund --loglevel=error"
    assert Path(prefix).parent == folder.parent
    assert sorted(path.name for path in folder.iterdir()) == [
        "node_modules",
        LOCK,
        MANIFEST,
    ]
    assert FrozenList(folder.parent.iterdir()) == (folder,)
    assert log.read_text(encoding="utf-8") == "npm said 0\n"


def test_a_failed_install_leaves_no_folder_behind(
    home: Path,
    tmp_path: Path,
) -> None:
    npm = Npm(status=3)
    given = npm.at(home, tmp_path / "cache")
    log = tmp_path / "npm.log"
    assert installed_tools(given, log=str(log)) == Verdict(
        status=Failed(reason=Reason(text=f"npm ci of {TOOLS} failed")),
    )
    assert calls(tmp_path / "cache")
    assert log.read_text(encoding="utf-8") == "npm said 3\n"
    assert not FrozenList(tools_folder(given).parent.iterdir())


def test_an_install_another_run_finished_first_is_used(
    home: Path,
    tmp_path: Path,
) -> None:
    folder = tools_folder(Npm().at(home, tmp_path / "cache"))
    npm = Npm(raced=folder)
    given = npm.at(home, tmp_path / "cache")
    assert installed_tools(given, log=str(tmp_path / "log")) == folder
    assert calls(tmp_path / "cache")
    assert FrozenList(folder.iterdir()) == (folder / "node_modules",)
    assert FrozenList(folder.parent.iterdir()) == (folder,)


def test_without_npm_the_install_is_skipped_with_a_fix(
    home: Path,
    tmp_path: Path,
) -> None:
    given = Npm().at(home, tmp_path / "cache", "npm")
    found = installed_tools(given, log=str(tmp_path / "log"))
    assert isinstance(found, Verdict)
    assert isinstance(found.status, Skipped)
    assert found.status.reason.text == "npm not installed"
    assert found.status.reason.fix
    assert not (tmp_path / "cache").exists()


def test_an_install_into_a_cache_it_cannot_write_names_the_cache(
    home: Path,
    tmp_path: Path,
) -> None:
    write(tmp_path, files=FrozenOrderedDict.of({"blocked": ""}))
    npm = Npm()
    with pytest.raises(OSError, match="blocked"):
        _ = installed_tools(
            npm.at(home, tmp_path / "blocked"),
            log=str(tmp_path / "log"),
        )
    assert not calls(tmp_path / "cache")


def test_the_typescript_language_fails_a_lock_off_its_pins_before_any_check_runs(
    home: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "project").mkdir()
    pins = (home / "tools.env").read_text(encoding="utf-8")
    write(
        home,
        files=FrozenOrderedDict.of({
            "tools.env": pins.replace("\nKNIP=", "\nKNIP=0.0.1\n#"),
        }),
    )
    shell = shells.shell(
        tmp_path / "project",
        environment=FrozenOrderedDict.of({"UV_PYTHON": "unset"}),
    )
    found = checked(
        Part(language="typescript", path=PurePosixPath()),
        selection=Selection(),
        shell=replace(shell, home=home),
        pins=ok(read_pins(home)),
    )
    assert found == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert f"not KNIP=0.0.1 from {home / 'tools.env'}" in captured.err


def test_the_cache_root_follows_the_environment(tmp_path: Path) -> None:
    xdg, local, home = (str(tmp_path / name) for name in ("xdg", "local", "h"))
    both = FrozenOrderedDict.of({"XDG_CACHE_HOME": xdg, "LOCALAPPDATA": local})
    assert cache_root(both) == tmp_path / "xdg" / "standards"
    assert cache_parts(both, home=home, platform=CachePlatform.WINDOWS) == (
        local,
        "standards",
    )
    assert (
        cache_root(FrozenOrderedDict.of({"HOME": home}))
        == tmp_path / "h" / ".cache" / "standards"
    )
