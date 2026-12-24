from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available
from standards_python.rules import std_api, symbol_rules
from tests.symbols import in_memory

FILE: Final = PurePosixPath("src/app/runner.py")
ROUTES: Final = """\
def executed(argv, **options): ...
class ToFile: ...
MERGED = sentinel()
checked = step(success)
"""
LEGACY: Final = "def command_logged(argv, **options): ...\n"


def reports(
    root: Path,
    text: str,
    *,
    api: str = ROUTES,
    exceptions: str = "",
) -> Iterator[str]:
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/command.py": api,
        }),
    )
    features = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({FILE: text}),
        exceptions=load(exceptions),
        selection=in_memory(root),
        policy=symbol_rules.Policy(provided=features),
    ).outcome()
    return (f.message for f in outcome.findings if f.rule == "logged-command")


@pytest.mark.parametrize(
    "text",
    FrozenList((
        "from std.command import command_logged\ncommand_logged(argv, log=out)",
        "from std.command import command_logged as log\nlog(argv, log=out)",
        "import std.command as cmd\ncmd.command_logged(argv, log=out)",
        "from std import command as cmd\ncmd.command_logged(argv, log=out)",
        "import std.command\nstd.command.command_logged(argv, log=out)",
        "async def run():\n    from std.command import command_logged as invoke\n    return await invoke(argv, log=out, group=True).limited(seconds=5)",
    )),
)
def test_logged_command_uses_the_new_routes(tmp_path: Path, text: str) -> None:
    (message,) = reports(tmp_path, text)
    assert 'ToFile(path=log, mode="append")' in message
    assert "stderr=MERGED" in message
    assert ">> checked" in message
    assert ".limited(seconds=seconds)" in message
    assert "Finished" in message
    assert "OSError" in message
    assert "status as data" in message


@pytest.mark.parametrize(
    "api",
    FrozenList((
        LEGACY,
        ROUTES + LEGACY,
        ROUTES.replace("checked =", "other ="),
        ROUTES.replace("MERGED =", "other ="),
        ROUTES.replace("class ToFile", "class Other"),
    )),
)
def test_existing_or_unavailable_api_does_not_require_migration(
    tmp_path: Path,
    api: str,
) -> None:
    code = (
        "from std.command import command_logged\ncommand_logged(argv, log=out)"
    )
    assert not FrozenList(reports(tmp_path, code, api=api))


def test_shadowed_launches_and_existing_routes_stay_intact(
    tmp_path: Path,
) -> None:
    code = """\
from std.command import command_logged, detached, executed, checked, ToFile, MERGED
from other import command_logged as log
import std.command as cmd

def run(command_logged, cmd):
    return command_logged(argv), cmd.command_logged(argv), log(argv)

def wait(argv):
    route = ToFile(path=out, mode="append")
    return executed(argv, stdout=route, stderr=MERGED) >> checked

def record(argv):
    return executed(argv, stdout=ToFile(path=out, mode="append"), stderr=MERGED)

def start(argv):
    return detached(argv, log=out)
"""
    assert not FrozenList(reports(tmp_path, code))


def test_waiver_applies_to_one_caller(tmp_path: Path) -> None:
    code = """\
from std.command import command_logged as invoke
def first(): return invoke(argv, log=out)
def second(): return invoke(argv, log=out)
"""
    waiver = (
        entry(FILE.as_posix(), rule="logged-command") + 'names = ["first"]\n'
    )
    (remaining,) = reports(tmp_path, code, exceptions=waiver)
    assert ">> checked" in remaining
