from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from standards_testkit.helpers import entry, load
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules import runtime_inputs
from standards_python.rules.symbol_rules import run

COMMAND: Final = "command-environment"
DIRECTORY: Final = "scratch-directory"
IMPORTS: Final = """\
from os import environ as host
from pathlib import Path as Folder
from tempfile import gettempdir as default_root
from shutil import rmtree as remove
from std.command import executed as launch
from std.effect import Environment as Active
from std.files import temp_directory as scratch, allocate_directory as keep
import std.command as commands
import os
"""
TYPES: Final = """\
from std.effect import Effect, Environment
from typing import Unpack, TypedDict
class Launch(TypedDict, total=False):
    env: object
    env_add: object
"""
LAUNCHES: Final = FrozenList("executed", "shown")
METHODS: Final = (
    TYPES
    + "".join(
        f"def {name}(argv, **options: Unpack[Launch]) -> Effect[int, OSError, Environment]: ...\n"
        for name in (*LAUNCHES, "command_lines")
    )
    + "def detached(argv, *, env=None, env_add=None) -> Effect[int, OSError, Environment]: ...\n"
)
FILES: Final = TYPES + (
    "def temp_directory(*, inside=None) -> Effect[object, OSError, Environment]: ...\n"
    "def allocate_directory(*, inside=None) -> Effect[object, OSError, Environment]: ...\n"
)
SCOPED: Final = """\
def run_check():
    folder = yield from keep(prefix="check-")
    try:
        return (yield from (argv >> launch(cwd=folder)))
    finally:
        remove(folder)
"""


def reports(
    root: Path,
    source: str,
    *,
    commands: str = METHODS,
    files: str = FILES,
    exceptions: str = "",
) -> OrderedSequence[str]:
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/effect.py": "class Environment: ...\nclass Effect: ...\n",
            "std/command.py": commands,
            "std/files.py": files,
        }),
    )
    outcome = run(
        root,
        sources=FrozenOrderedDict.of({
            PurePosixPath("app.py"): IMPORTS + source
        }),
        exceptions=load(exceptions),
        index=partial(indexed, root=root),
    )
    return FrozenList.of(
        report.rule
        for report in outcome.findings
        if report.rule in {COMMAND, DIRECTORY, "nested-calls"}
    )


@pytest.mark.parametrize("name", LAUNCHES)
def test_a_step_that_runs_a_command_accepts_runtime_overrides(
    tmp_path: Path,
    name: str,
) -> None:
    source = f"argv >> commands.{name}(env={{**os.environ, **extra}})"
    assert reports(tmp_path, source) == (COMMAND,)


@pytest.mark.parametrize("name", FrozenList("command_lines", "detached"))
def test_a_resolved_command_accepting_runtime_overrides(
    tmp_path: Path,
    name: str,
) -> None:
    source = f"commands.{name}(argv, env={{**os.environ, **extra}})"
    assert reports(tmp_path, source) == (COMMAND,)


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "argv >> launch(env=host | extra)",
        "argv >> launch(env=host.copy())",
        "argv >> launch(env=dict(os.environ))",
        "argv >> launch(env={**host})",
        "argv >> launch(env={**host, 'X': value})",
        "def run():\n    active = yield from Active.need()\n    return (yield from (argv >> launch(env=active | extra)))",
        "async def start():\n    env = await Active.need()\n    return await (argv >> launch(env={**env, **extra}))",
        "async def start():\n    return await (argv >> launch(env=(await Active.need()) | extra))",
    ),
)
def test_overlay_uses_the_supplied_environment(
    tmp_path: Path,
    source: str,
) -> None:
    assert reports(tmp_path, source) == (COMMAND,)


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "scratch(prefix='run-', inside=Folder(default_root()))",
        "keep(inside=Folder(os.environ.get('TMPDIR')))",
        "scratch(inside=Folder(host.get('TMPDIR') or default_root()))",
        "keep(inside=Folder(host.get('TMPDIR', default_root())))",
        SCOPED,
        SCOPED.replace(
            "keep(prefix", "keep(inside=Folder(default_root()), prefix"
        ),
    ),
)
def test_check_local_directories_report_once(
    tmp_path: Path,
    source: str,
) -> None:
    assert reports(tmp_path, source) == (DIRECTORY,)


@pytest.mark.parametrize(
    "source",
    FrozenList(
        "argv >> launch(env={})",
        "argv >> launch(env=toolchain)",
        "argv >> launch(env=env | extra)",
        "argv >> launch(env=dict(filtered))",
        "argv >> launch(env={k: host[k] for k in allowed})",
        "argv >> launch(env={**other, **host})",
        "argv >> launch(env_add=host)",
        "argv >> launch(env=host | extra, env_add=extra)",
        "argv >> other.executed(env=host | extra)",
        "data = os.environ | overrides",
        "def start(host): return argv >> launch(env=host | extra)",
        "def start(launch): return argv >> launch(env=host | extra)",
        "scratch(inside=staging)",
        "keep(inside=Folder(host.get('CARGO_TARGET_DIR')))",
        "keep(inside=Folder(host.get('TMPDIR') or '/custom'))",
        "keep(inside=Folder(host.get('TMPDIR', '/custom')))",
        "def start(default_root): return scratch(inside=Folder(default_root()))",
        "def start(os): return scratch(inside=Folder(os.environ.get('TMPDIR')))",
        "keep(prefix='mutation.')",
        SCOPED.replace("remove(folder)", "remove(stale)"),
        SCOPED.replace("cwd=folder", "cwd=other"),
        SCOPED.replace("argv >> launch(", "commands.detached(argv, "),
        SCOPED.replace("return (yield", "save(folder)\n        return (yield"),
        SCOPED.replace("remove(folder)", "archive(folder)"),
    ),
)
def test_leave_explicit_bases_and_other_ownership_alone(
    tmp_path: Path,
    source: str,
) -> None:
    assert all(rule == "nested-calls" for rule in reports(tmp_path, source))


def test_legacy_signatures_do_not_offer_new_services(tmp_path: Path) -> None:
    source = "argv >> launch(env=host | extra)\nscratch(inside=Folder(default_root()))"
    previous = (
        TYPES + "def executed(argv, *, env=None) -> Effect[int, OSError]: ...\n"
    )
    assert reports(
        tmp_path,
        source,
        commands=previous,
        files=FILES.replace(", Environment]", "]"),
    ) == ("nested-calls",)
    assert not reports(
        tmp_path,
        "argv >> launch(env=host | extra)",
        commands=METHODS.replace("env_add:", "unused:"),
    )


def test_one_named_command_exception_keeps_other_calls(tmp_path: Path) -> None:
    assert reports(
        tmp_path,
        "def exact(): return argv >> launch(env=host | extra)\ndef other(): return argv >> launch(env=host | extra)",
        exceptions=entry("app.py", rule=COMMAND) + 'names = ["exact"]\n',
    ) == (COMMAND,)


def test_a_specific_parent_remedy_replaces_only_the_redundant_chain(
    tmp_path: Path,
) -> None:
    source = "scratch(prefix='run-', inside=Folder(default_root()))"
    assert reports(tmp_path, source) == (DIRECTORY,)
    assert reports(tmp_path, source, files="") == ("nested-calls",)
    assert reports(tmp_path, f"submit({source})") == (
        "nested-calls",
        DIRECTORY,
    )


def test_immutable_replacements_belong_to_the_resolved_overlay_only(
    tmp_path: Path,
) -> None:
    line = "argv >> launch(env={**host, **overrides})"
    unrelated = "save({**host, **overrides})"
    body = f"{line}\n{unrelated}\n"
    path = PurePosixPath("app.py")
    sources = FrozenOrderedDict.of({path: IMPORTS + body})
    candidates = FrozenList.of(
        Match(
            path=path,
            rule="immutable-literals",
            line=row,
            column=text.index("{"),
            message="literal",
            item=UNNAMED,
        )
        for row, text in enumerate(body.splitlines(), start=10)
    )
    assert reports(tmp_path, body) == (COMMAND,)
    kept = runtime_inputs.without_overlays(
        candidates, sources=sources, index=partial(indexed, root=tmp_path)
    )
    assert FrozenList.of(item.line for item in kept) == (11,)
    assert not reports(tmp_path, body, commands="")
    legacy = runtime_inputs.without_overlays(
        candidates, sources=sources, index=partial(indexed, root=tmp_path)
    )
    assert FrozenList.of(legacy) == candidates
