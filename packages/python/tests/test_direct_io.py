from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.values import Outcome
from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from standards_python.rules.banned import FULL_PROJECT, RuleScope, run

SOURCE: Final = PurePosixPath("src/app/shell/example.py")


def checked(
    text: str,
    *,
    path: PurePosixPath = SOURCE,
    exceptions: str = "",
    scope: RuleScope = FULL_PROJECT,
) -> Outcome:
    return run(
        FrozenList(),
        sources=FrozenOrderedDict.of({path: text}),
        exceptions=load(exceptions),
        standard=FrozenList(),
        scope=scope,
    )


def test_io_and_resource_diagnostics_keep_their_order_across_files() -> None:
    test = PurePosixPath("tests/test_example.py")
    sources = FrozenOrderedDict.of({
        test: "from random import randint\nrandint(1, 2)\n",
        SOURCE: """\
from pathlib import Path
from sqlite3 import connect

connection = connect("file")
Path("x").read_text()
""",
    })
    outcome = run(
        FrozenList(),
        sources=sources,
        exceptions=load(None),
        standard=FrozenList(),
    )
    assert FrozenList(
        (issue.path, issue.rule, issue.line) for issue in outcome.findings
    ) == (
        (SOURCE, "direct-io", 4),
        (SOURCE, "direct-io", 5),
        (SOURCE, "acquire-in-with", 4),
        (test, "deterministic-test-input", 2),
    )


DATABASE: Final = """\
from contextlib import closing as close, contextmanager as manager
from functools import partial
from sqlite3 import Error, connect as open_db
from std.effect import entered

@manager
def database(path):
    with close(open_db(path)) as connection:
        yield connection

def acquire(path):
    return entered(partial(database, path), catching=Error)
"""


def test_a_closing_connection_provider_can_be_entered_synchronously() -> None:
    assert checked(DATABASE).findings == ()
    explicit = DATABASE.replace(
        "with close(open_db(path)) as connection:\n        yield connection",
        """connection = open_db(path)
    try:
        yield connection
    finally:
        connection.close()""",
    )
    assert not FrozenList(
        issue
        for issue in checked(explicit).findings
        if issue.rule in {"acquire-in-with", "direct-io"}
    )


@pytest.mark.parametrize(
    "transaction",
    FrozenList((
        "as connection, connection:\n        yield connection",
        "as connection:\n        with connection:\n            yield connection",
    )),
)
def test_a_transaction_inside_a_closing_provider_is_safe(
    transaction: str,
) -> None:
    source = DATABASE.replace(
        "as connection:\n        yield connection", transaction
    )
    assert checked(source).findings == ()


@pytest.mark.parametrize(
    "manager",
    FrozenList((
        DATABASE.replace("@manager", "@other"),
        DATABASE.replace(
            "as connection:", "as connection, other as connection:"
        ),
        DATABASE.replace(
            "yield connection",
            "with other as connection:\n            yield connection",
        ),
        DATABASE.replace(
            "contextmanager as manager", "asynccontextmanager as manager"
        ).replace("def database", "async def database"),
        DATABASE.replace("yield connection", "yield other"),
        DATABASE.replace(
            "yield connection", "connection = other\n        yield connection"
        ),
        DATABASE.replace("@manager\n", ""),
        DATABASE.replace("yield connection", "yield open_db(path)"),
    )),
)
def test_only_a_yielded_owned_synchronous_connection_is_a_provider(
    manager: str,
) -> None:
    actual = checked(manager)
    assert any(item.rule == "direct-io" for item in actual.findings)


@pytest.mark.parametrize(
    "statement",
    FrozenList((
        "return open_db(path)",
        "with open_db(path) as db:\n        yield db",
    )),
)
@pytest.mark.parametrize("prefix", FrozenList(("", "async ")))
def test_a_transaction_cannot_close_a_connection(
    statement: str,
    prefix: str,
) -> None:
    source = f"""from sqlite3 import connect as open_db
{prefix}def work(path):
    {statement}
"""
    found = checked(source).findings
    assert FrozenOrderedSet(item.rule for item in found) == FrozenOrderedSet((
        "direct-io",
        "acquire-in-with",
    ))
    (ownership,) = (item for item in found if item.rule == "acquire-in-with")
    assert "closing" in ownership.message
    assert "key.managed(acquire, release)(argument)(work)" in ownership.message
    (io,) = (item for item in found if item.rule == "direct-io")
    assert "db[acquire](summary)" in io.message
    assert "db.built_by(acquire(path))" in io.message
    assert "catching=Error" in io.message
    assert "opening thread" in io.message
    assert "@effect" not in io.message
    assert "outside an async body" not in io.message


def test_a_provider_cannot_hide_an_unrelated_open_or_a_second_connection() -> (
    None
):
    source = DATABASE.replace(
        "yield connection",
        "other = open_db(path)\n        open(path)\n        yield connection",
    )
    assert FrozenList(
        item.line
        for item in checked(source).findings
        if item.rule == "direct-io"
    ) == (9, 10)
    assert (
        checked("def work(connect, path): return connect(path)\n").findings
        == ()
    )


@pytest.mark.parametrize(
    ("body", "lines"),
    FrozenList((
        ("    db = connect(path)\n", FrozenList((5,))),
        ("    with connect(path) as db:\n        yield db\n", FrozenList((5,))),
        (
            "    with closing(connect(path)) as db:\n        yield db\n",
            FrozenList(),
        ),
        (
            "    db = connect(path)\n    try:\n        yield db\n    finally:\n        db.close()\n",
            FrozenList(),
        ),
        (
            "    db = connect(path)\n    try:\n        yield something\n    finally:\n        db.close()\n",
            FrozenList((5,)),
        ),
    )),
)
def test_a_database_connection_needs_a_closing_scope(
    body: str,
    lines: OrderedSequence[int],
) -> None:
    declaration = (
        "from sqlite3 import connect\n"
        "from contextlib import closing, contextmanager\n"
        "@contextmanager\n"
        "def database(path):\n"
    )
    text = declaration + body
    assert (
        FrozenList(
            finding.line
            for finding in checked(text).findings
            if finding.rule == "acquire-in-with"
        )
        == lines
    )


def test_a_process_is_owned_only_by_its_with_item() -> None:
    text = (
        "from subprocess import Popen as spawn\n"
        "async def work(argv):\n"
        "    with spawn(argv):\n"
        "        spawn(argv)\n"
        "async def shadowed(spawn, argv):\n"
        "    spawn(argv)\n"
    )
    assert FrozenList(
        (finding.rule, finding.line)
        for finding in checked(text, scope=RuleScope(role="runtime")).findings
    ) == (("acquire-in-with", 4),)


@pytest.mark.parametrize(
    ("step", "fix"),
    FrozenList((
        ("make()", "temp_directory"),
        ("launch(path, argv, env)", "waitpid"),
        ("os.posix_spawnp(path, argv, env)", "waitpid"),
        ("lock(fd, ex | locks.LOCK_NB)", "LOCK_UN"),
        ("lock(fd, locks.LOCK_SH)", "LOCK_UN"),
        ("Worker(target=job).start()", "std"),
    )),
)
def test_unnamed_resources_need_an_api_specific_cleanup(
    step: str,
    fix: str,
) -> None:
    text = (
        "import os\n"
        "from os import posix_spawn as launch\n"
        "from tempfile import mkdtemp as make\n"
        "from threading import Thread as Worker\n"
        "import fcntl as locks\n"
        "from fcntl import flock as lock, LOCK_EX as ex\n"
        "async def execute():\n"
        f"    {step}\n"
    )
    (finding,) = checked(text).findings
    assert finding.rule == "acquire-in-with"
    assert fix in finding.message


PUBLIC_RESOURCES: Final = (
    "import fcntl as locks\n"
    "from os import posix_spawnp as spawn, waitpid as wait\n"
    "from tempfile import mkdtemp as make\n"
    "from shutil import rmtree as remove\n"
    "from contextlib import asynccontextmanager\n"
    "@asynccontextmanager\n"
    "async def owner(fd):\n"
)


@pytest.mark.parametrize(
    ("acquire", "name", "release"),
    FrozenList((
        ("folder = make()", "folder", "remove(folder)"),
        ("pid = spawn(path, argv, env)", "pid", "wait(pid, 0)"),
        (
            "locks.flock(fd, locks.LOCK_EX)",
            "fd",
            "locks.flock(fd, locks.LOCK_UN)",
        ),
    )),
)
def test_the_manager_releases_the_resource_it_yields(
    acquire: str,
    name: str,
    release: str,
) -> None:
    body = f"    {acquire}\n    try:\n        yield {name}\n    finally:\n"
    managed = PUBLIC_RESOURCES + body
    assert checked(managed + f"        {release}\n").findings == ()
    mismatched = release.replace(f"({name}", "(other")
    (finding,) = checked(managed + f"        {mismatched}\n").findings
    assert finding.rule == "acquire-in-with"


def test_closing_the_owned_descriptor_releases_its_lock() -> None:
    managed = (
        "from contextlib import asynccontextmanager\n"
        "import os\n"
        "from os import close\n"
        "import fcntl\n"
        "@asynccontextmanager\n"
        "async def granted(path):\n"
        "    slot = os.open(path, os.O_RDWR)\n"
        "    try:\n"
        "        fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "        yield slot\n"
        "    finally:\n"
        "        close(slot)\n"
    )
    assert checked(managed).findings == ()
    for broken in (
        managed.replace("close(slot)", "close(other)"),
        managed.replace("flock(slot", "flock(other"),
        managed.replace("yield slot", "slot = other\n        yield slot"),
    ):
        (finding,) = checked(broken).findings
        assert finding.rule == "acquire-in-with"


def test_nonblocking_wait_does_not_prove_the_child_has_exited() -> None:
    text = PUBLIC_RESOURCES + (
        "    pid = spawn(path, argv, env)\n"
        "    try:\n"
        "        yield pid\n"
        "    finally:\n"
        "        wait(pid, flags)\n"
    )
    (finding,) = checked(text).findings
    assert finding.rule == "acquire-in-with"


def test_unlock_and_shadowed_factories_do_not_acquire_resources() -> None:
    text = (
        "from fcntl import flock, LOCK_UN\n"
        "from threading import Thread\n"
        "from tempfile import mkdtemp\n"
        "def leave(fd, Thread, mkdtemp):\n"
        "    flock(fd, LOCK_UN)\n"
        "    Thread().start()\n"
        "    mkdtemp()\n"
    )
    assert checked(text).findings == ()


def test_shell_methods_use_injected_effects_after_construction() -> None:
    text = (
        "from time import time as clock\n"
        "from subprocess import run as launch\n"
        "class ProcessIndexer:\n"
        "    @classmethod\n"
        "    async def start(cls, argv):\n"
        "        launched = launch(argv)\n"
        "        return cls(launched, clock())\n"
        "    @classmethod\n"
        "    async def stamp(cls):\n"
        "        return clock()\n"
        "    async def refresh(self, argv):\n"
        "        launch(argv)\n"
        "        self.start(argv)\n"
        "    async def current(self, clock):\n"
        "        return clock()\n"
    )
    scope = RuleScope(shell=FrozenOrderedSet((SOURCE,)))
    assert FrozenList(
        (finding.rule, finding.line)
        for finding in checked(text, scope=scope).findings
        if finding.rule == "effects-are-collaborators"
    ) == (("effects-are-collaborators", 10), ("effects-are-collaborators", 12))


@pytest.mark.parametrize(
    ("imports", "operation", "api", "alternative"),
    FrozenList((
        ("", "open(path)", "builtins.open", "@effect"),
        ("", "print(path)", "builtins.print", "@effect"),
        ("import io\n", "io.open(path)", "io.open", "@effect"),
        (
            "import pathlib as disk\n",
            "disk.Path(path).read_bytes()",
            "pathlib.Path.read_bytes",
            "source >> read(bytes)",
        ),
        (
            "from pathlib import Path as File\n",
            "File(path).write_bytes(data)",
            "pathlib.Path.write_bytes",
            "data >> write(bytes) >> target",
        ),
        (
            "import tempfile as tmp\n",
            "tmp.TemporaryDirectory()",
            "tempfile.TemporaryDirectory",
            "std.files.temp_directory",
        ),
        ("import os\n", "os.unlink(path)", "os.unlink", "@effect"),
        ("import shutil\n", "shutil.copy(a, b)", "shutil.copy", "@effect"),
        ("import socket\n", "socket.socket()", "socket.socket", "@effect"),
    )),
)
def test_a_direct_call_requires_an_async_body(
    imports: str,
    operation: str,
    api: str,
    alternative: str,
) -> None:
    text = f"{imports}def work():\n    {operation}\n"
    sync = checked(text)
    (finding,) = (found for found in sync.findings if found.rule == "direct-io")
    assert finding.rule == "direct-io"
    assert api in finding.message
    assert alternative in finding.message

    async_text = f"{imports}async def work():\n    {operation}\n"
    asynchronous = checked(async_text)
    assert all(found.rule != "direct-io" for found in asynchronous.findings)


def test_paths_resolve_by_annotation_instead_of_member_name() -> None:
    text = (
        "from pathlib import Path as LocalPath\n"
        "def work(path: LocalPath, other: Page):\n"
        "    path.read_bytes()\n"
        "    other.read_bytes()\n"
    )
    outcome = checked(text)
    (finding,) = outcome.findings
    assert finding.line == 3


def test_only_the_async_body_permits_io() -> None:
    text = (
        "print('module')\n"
        "@wrap(open('decorator'))\n"
        "async def work(default=open('default')):\n"
        "    print('body')\n"
        "    def nested():\n"
        "        print('nested')\n"
        "    callback = lambda: print('callback')\n"
        "    async def later(default=open('inside async')):\n"
        "        print('async again')\n"
    )
    outcome = checked(text)
    assert FrozenList(
        finding.line
        for finding in outcome.findings
        if finding.rule == "direct-io"
    ) == (
        1,
        2,
        3,
        6,
        7,
    )


def test_local_definitions_and_parameters_shadow_io_names() -> None:
    text = (
        "import subprocess as process\n"
        "def work(process, open):\n"
        "    process.run(argv)\n"
        "    open(path)\n"
        "def other():\n"
        "    from other import print\n"
        "    print(path)\n"
    )
    outcome = checked(text)
    assert not outcome.findings


def test_a_named_exception_covers_only_its_nested_function() -> None:
    text = (
        "class Store:\n"
        "    def read(self):\n"
        "        def nested():\n"
        "            print('accepted')\n"
        "        print('reported')\n"
    )
    exceptions = (
        entry(SOURCE.as_posix(), rule="direct-io")
        + 'names = ["app.shell.example.Store.read.nested"]\n'
    )
    outcome = checked(text, exceptions=exceptions)
    (finding,) = outcome.findings
    assert finding.line == 5

    updated = text.replace("print('accepted')", "pass")
    stale = checked(updated, exceptions=exceptions)
    assert any(
        "names `app.shell.example.Store.read.nested`, which matches no finding"
        in finding.message
        for finding in stale.findings
    )


def test_runtime_and_test_code_can_run_their_own_io() -> None:
    text = "def show():\n    print(path)\n"
    assert not checked(text, scope=RuleScope(role="runtime")).findings
    assert not checked(text, path=PurePosixPath("tests/test_data.py")).findings


def test_relative_imports_are_not_standard_library_apis() -> None:
    text = (
        "from .subprocess import run as launch\n"
        "from .pathlib import Path\n"
        "def work(path: Path):\n"
        "    launch(argv)\n"
        "    path.read_bytes()\n"
        "    Path('local').read_bytes()\n"
    )
    assert not checked(text).findings


def test_a_class_member_does_not_shadow_the_builtin_in_a_method() -> None:
    text = "class Store:\n    def open(self):\n        with open('file'):\n            pass\n"
    (finding,) = checked(text).findings
    assert "builtins.open" in finding.message


def test_path_bindings_follow_constructors_and_comprehension_scopes() -> None:
    text = (
        "from pathlib import Path as LocalPath\n"
        "def work(path: 'LocalPath'):\n"
        "    values = [path.read_bytes() for path in pages]\n"
        "    path.read_bytes()\n"
        "    output = LocalPath('output')\n"
        "    output.write_bytes(contents)\n"
        "    transient = LocalPath('other')\n"
        "    transient = Page()\n"
        "    transient.read_bytes()\n"
    )
    outcome = checked(text)
    assert FrozenList(finding.line for finding in outcome.findings) == (4, 6)


def test_path_bindings_follow_joins_aliases_and_path_members() -> None:
    text = (
        "from pathlib import Path as LocalPath\n"
        "def work(root: LocalPath, name: str):\n"
        "    target = root / name\n"
        "    target.read_bytes()\n"
        "    alias = target\n"
        "    alias.parent.mkdir()\n"
        "    (LocalPath('root') / name).write_bytes(data)\n"
        "    (root / name / 'child').is_file()\n"
        "    root.joinpath(name).with_suffix('.py').unlink()\n"
    )
    assert FrozenList(finding.line for finding in checked(text).findings) == (
        4,
        6,
        7,
        8,
        9,
    )


def test_division_and_pure_path_joins_do_not_introduce_disk_bindings() -> None:
    text = (
        "from pathlib import Path, PurePosixPath\n"
        "def work(pure: PurePosixPath, other: ForeignPath):\n"
        "    (pure / 'file').read_bytes()\n"
        "    alias = other / 'file'\n"
        "    alias.parent.mkdir()\n"
        "    replaced = Path('root')\n"
        "    replaced = pure / 'file'\n"
        "    replaced.read_bytes()\n"
    )
    assert not checked(text).findings


def test_a_named_exception_does_not_cover_a_second_module() -> None:
    text = "def read():\n    print(path)\n"
    other = PurePosixPath("src/app/shell/other.py")
    excepted = entry("src/app/shell/*.py", rule="direct-io") + (
        'names = ["app.shell.example.read"]\n'
    )
    verdict = run(
        FrozenList(),
        sources=FrozenOrderedDict.of({SOURCE: text, other: text}),
        exceptions=load(excepted),
        standard=FrozenList(),
    )
    (finding,) = verdict.findings
    assert finding.path == other


@pytest.mark.parametrize(
    ("imports", "header", "operation"),
    FrozenList((
        (
            "from std.runtime import run as execute\nfrom std.effect import do as steps",
            "@steps\ndef process():",
            "execute(work)",
        ),
        (
            "from std import runtime as edge\nfrom std import effect as fx",
            "@fx.do\ndef process():",
            "work > edge.run",
        ),
        (
            "import std.runtime",
            "async def process():",
            "std.runtime.run < work",
        ),
        (
            "import std.runtime as entry\nfrom std.effect import catching",
            "@catching(OSError)\nasync def process():",
            "entry.run(work, core_limit=1)",
        ),
        (
            "from std.runtime import run\nfrom std.effect import effect",
            "@effect\nasync def process():",
            "run(work)",
        ),
    )),
)
def test_an_effect_body_cannot_start_its_own_runtime(
    imports: str,
    header: str,
    operation: str,
) -> None:
    text = f"{imports}\n{header}\n    return {operation}\n"
    (finding,) = checked(text).findings
    assert finding.rule == "nested-effect-run"
    assert finding.line == text.count("\n")
    assert "yield from" in finding.message
    assert "await" in finding.message


def test_nested_run_recognizes_only_the_std_runner_in_its_own_scope() -> None:
    text = (
        "from std.effect import do\n"
        "from std.runtime import run\n"
        "from std.result import do as collect\n"
        "def main():\n"
        "    return work > run\n"
        "@collect\n"
        "def gather():\n"
        "    return work > run\n"
        "@do\n"
        "def steps(run):\n"
        "    yield from run(work)\n"
        "async def process(default=work > run):\n"
        "    def entry():\n"
        "        return work > run\n"
        "    callback = lambda: work > run\n"
        "    return service.run(work)\n"
        "async def shadowed():\n"
        "    from .runtime import run\n"
        "    return run(work)\n"
    )
    assert not checked(text).findings


def test_effect_steps_still_need_an_async_body_for_direct_io() -> None:
    text = (
        "from std.effect import do\n"
        "from std.runtime import run\n"
        "@do\n"
        "def steps():\n"
        "    print('message')\n"
        "    yield from work\n"
        "    return other > run\n"
        "async def deliver():\n"
        "    return work > run\n"
    )
    exceptions = entry(SOURCE.as_posix(), rule="nested-effect-run") + (
        'names = ["app.shell.example.steps"]\n'
    )
    assert FrozenList(
        (finding.rule, finding.line)
        for finding in checked(text, exceptions=exceptions).findings
    ) == (("direct-io", 5), ("nested-effect-run", 9))
    assert not checked(text, path=PurePosixPath("tests/test_data.py")).findings


@pytest.mark.parametrize("api", FrozenList(("posix_spawn", "posix_spawnp")))
def test_process_guidance_distinguishes_launch_from_supervision(
    api: str,
) -> None:
    text = (
        "import os\n"
        f"from os import {api} as start\n"
        "async def start_workers(argv, env):\n"
        f"    _ = os.{api}(program, argv, env)\n"
        "    _ = start(program, argv, env, setpgroup=0)\n"
        "async def other(start, argv, env):\n"
        "    _ = start(program, argv, env, setpgroup=0)\n"
    )
    first, second = checked(text).findings
    assert first.line == 4
    assert second.line == 5
    for finding in (first, second):
        assert finding.rule == "acquire-in-with"
        assert "ToFile" in finding.message
        assert ">> checked" in finding.message
        assert "std.command.detached" in finding.message
        assert "waitpid" in finding.message
        assert "PID" in finding.message


def test_the_std_command_steps_already_own_the_launcher() -> None:
    text = (
        "from std.command import MERGED, ToFile, checked, detached, executed\n"
        "async def start_workers(argv, log):\n"
        "    first = await detached(argv, log=log)\n"
        "    output = ToFile(path=log, mode='append')\n"
        "    second = await (executed(argv, stdout=output, stderr=MERGED) >> checked)\n"
        "    return first, second\n"
    )
    assert not checked(text).findings


LAUNCHER: Final = (
    "from os import environ, posix_spawnp\n"
    "from sys import argv\n"
    'if __name__ == "__main__":\n'
    "    _, locale, program, *args = argv\n"
    "    _ = posix_spawnp(program, (program, *args), environ, setpgroup=0)\n"
)


def test_only_the_final_worker_handoff_in_the_runtime_launcher_is_owned() -> (
    None
):
    path = PurePosixPath("src/std/_launch.py")
    runtime = RuleScope(role="runtime")
    assert not checked(LAUNCHER, path=path, scope=runtime).findings
    misplaced = PurePosixPath("src/app/_launch.py")
    assert checked(LAUNCHER, path=misplaced, scope=runtime).findings
    assert any(
        finding.rule == "acquire-in-with"
        for finding in checked(LAUNCHER, path=path).findings
    )
    extra = LAUNCHER.replace(
        "    _ = posix_spawnp",
        "    _ = posix_spawnp(program, args, environ)\n    _ = posix_spawnp",
    )
    (earlier,) = checked(extra, path=path, scope=runtime).findings
    assert earlier.rule == "acquire-in-with"
    assert earlier.line == 5
    for unsafe in (
        LAUNCHER.replace("setpgroup=0", "setpgroup=1"),
        LAUNCHER.replace("program, *args)", "other, *args)"),
        LAUNCHER.replace("if __name__", "if invoked"),
        LAUNCHER.replace("posix_spawnp", "posix_spawn"),
        LAUNCHER.replace("_ = posix_spawnp", "pid = posix_spawnp"),
    ):
        (violation,) = checked(unsafe, path=path, scope=runtime).findings
        assert violation.rule == "acquire-in-with"


@pytest.mark.parametrize(
    ("header", "operation"),
    FrozenList((
        ("@fx.effect\nasync def handle():", "await enter(work)"),
        (
            "@fx.catching(OSError)\nasync def handle():",
            "await (work > rt.run_async)",
        ),
        ("@fx.effect\nasync def handle():", "await (enter < work)"),
        ("@fx.do\ndef handle():", "rt.run_async(work)"),
        ("@fx.effect\nasync def handle():", "await enter(found=work)"),
        (
            "@fx.effect\nasync def handle():",
            "await (work > enter(core_limit=1))",
        ),
        (
            "@fx.effect\nasync def handle():",
            "await (enter(core_limit=2) < work)",
        ),
    )),
)
def test_std_work_already_has_a_runtime(header: str, operation: str) -> None:
    text = (
        "from std import effect as fx, runtime as rt\n"
        "from std.runtime import run_async as enter\n"
        f"{header}\n    return {operation}\n"
    )
    (found,) = checked(text).findings
    assert found.rule == "nested-effect-run"
    assert "run_async" in found.message
    assert "await work" in found.message


def test_external_hosts_and_shadowed_runners_do_not_prove_nested_entry() -> (
    None
):
    text = """\
from std.runtime import run_async as enter
from std.effect import effect as wrap
from std.result import catching
async def callback():
    configured = enter(core_limit=1)
    await (work > enter)
    await (work > enter(core_limit=2))
    await (work > configured)
    await unrelated.enter(work)
@catching(OSError)
async def unrelated():
    return await (work > enter)
@wrap
async def handle(enter):
    await enter(work)
    return await work
@wrap
async def outer():
    async def callback():
        return await (work > enter)
    return callback
def shadow(wrap):
    @wrap
    async def f():
        return await (work > enter)
@wrap
async def active():
    configured = enter(core_limit=1)
    return await work
"""
    assert not checked(text).findings


@pytest.mark.parametrize(
    ("header", "worker"),
    FrozenList((
        (
            "def serve():\n    with Pool(max_workers=1) as worker:\n",
            "        worker",
        ),
        ("def serve(worker: Pool):\n", "    worker"),
        ("def serve():\n    worker = Pool()\n", "    worker"),
        ("def serve():\n", "    Pool()"),
    )),
)
def test_waiting_for_a_thread_to_run_std_restarts_the_runtime(
    header: str,
    worker: str,
) -> None:
    text = (
        "from concurrent.futures import ThreadPoolExecutor as Pool\n"
        "from std import runtime as rt\n"
        f"{header}{worker}.submit(rt.run, work, core_limit=1).result()\n"
    )
    (found,) = checked(text).findings
    assert found.rule == "nested-effect-run"
    assert "thread" in found.message
    assert "startup" in found.message
    assert not checked(
        text, path=PurePosixPath("tests/test_runtime.py")
    ).findings


def test_a_blocking_handoff_requires_both_a_thread_executor_and_std_run() -> (
    None
):
    text = """\
from concurrent.futures import ThreadPoolExecutor
from std.runtime import run
def unrelated(worker):
    return worker.submit(run, work).result()
def shadowed(run):
    with ThreadPoolExecutor() as worker:
        return worker.submit(run, work).result()
def local(ThreadPoolExecutor):
    with ThreadPoolExecutor() as worker:
        return worker.submit(run, work).result()
def other():
    with ThreadPoolExecutor() as worker:
        worker.submit(service.run, work).result()
        worker.submit(run, work)
        worker = custom
        worker.submit(run, work).result()
"""
    assert not checked(text).findings


def test_the_runtime_implementation_still_needs_resource_ownership() -> None:
    text = (
        "from std.runtime import run\n"
        "async def launch():\n"
        "    open(path)\n"
        "    return run(work)\n"
    )
    path = PurePosixPath("src/std/runtime.py")
    scope = RuleScope(role="runtime")
    (found,) = checked(text, path=path, scope=scope).findings
    assert found.rule == "acquire-in-with"
    assert len(checked(text, scope=scope).findings) == 2
    assert len(checked(text, path=path).findings) == 2


@pytest.mark.parametrize(
    ("imports", "operation", "api"),
    FrozenList((
        (
            "from subprocess import run as launch",
            "launch(argv)",
            "subprocess.run",
        ),
        (
            "import subprocess as sp",
            "sp.check_call(argv)",
            "subprocess.check_call",
        ),
        ("from os import popen", "popen(command)", "os.popen"),
        ("import os as system", "system.system(command)", "os.system"),
        (
            "import asyncio as aio",
            "aio.create_subprocess_exec(*argv)",
            "asyncio.create_subprocess_exec",
        ),
        (
            "from asyncio.subprocess import create_subprocess_shell as launch",
            "launch(command)",
            "asyncio.subprocess.create_subprocess_shell",
        ),
    )),
)
def test_commands_need_std_in_both_sync_and_async_functions(
    imports: str,
    operation: str,
    api: str,
) -> None:
    text = (
        f"{imports}\n"
        "from std.effect import effect\n"
        f"def first(): return {operation}\n"
        f"async def second(): return {operation}\n"
        "@effect\n"
        f"async def third(): return {operation}\n"
    )
    found = checked(text, path=SOURCE.with_suffix(".pyw")).findings
    assert FrozenList(f.line for f in found) == (3, 4, 6)
    for finding in found:
        assert finding.rule == "direct-io"
        assert api in finding.message
        assert "std.command.command" in finding.message
        assert "executed" in finding.message
        assert "command_status" in finding.message
        assert "@effect" not in finding.message
        assert "outside an async body" not in finding.message
    assert not checked(text, scope=RuleScope(role="runtime")).findings


def test_command_guidance_respects_aliases_scheduling_and_named_waivers() -> (
    None
):
    text = (
        "from asyncio import create_subprocess_exec as spawn\n"
        "from std.command import executed, command_status, command, command_lines\n"
        "async def allowed(spawn, argv):\n"
        "    await spawn(*argv)\n"
        "    return executed(argv), command_status(argv), command(argv), command_lines(argv)\n"
        "async def one(argv): return await spawn(*argv)\n"
        "async def other(argv): return await spawn(*argv)\n"
    )
    exceptions = (
        entry(SOURCE.as_posix(), rule="direct-io")
        + 'names = ["app.shell.example.one"]\n'
    )
    (finding,) = checked(text, exceptions=exceptions).findings
    assert finding.line == 7
    assert finding.rule == "direct-io"
    changed = text.replace("await spawn(*argv)", "executed(argv)")
    (stale,) = checked(changed, exceptions=exceptions).findings
    assert "matches no finding" in stale.message


def test_a_managed_popen_still_bypasses_std() -> None:
    text = (
        "from subprocess import Popen as start\n"
        "async def worker(argv):\n"
        "    with start(argv):\n"
        "        start(argv)\n"
    )
    found = checked(text).findings
    assert FrozenList(f.line for f in found if f.rule == "direct-io") == (3, 4)
    assert FrozenList(f.line for f in found if f.rule == "acquire-in-with") == (
        4,
    )
    assert all("std.command" in f.message for f in found)


@pytest.mark.parametrize(
    "operation",
    FrozenList((
        "rt.run_async(work)",
        "rt.run_async(found=work)",
        "enter(work, core_limit=1)",
        "enter(work=task)",
    )),
)
def test_async_hosts_use_the_terminal_in_a_pipeline(operation: str) -> None:
    source = (
        "from std import runtime as rt\n"
        "from std.runtime import run_async as enter\n"
        "async def callback():\n"
        f"    return await {operation}\n"
    )
    (found,) = checked(source).findings
    assert found.rule == "run-async-argument"
    assert found.line == 4
    assert "await (work > run_async)" in found.message
    assert "await (work > run_async(core_limit=1))" in found.message
    assert "inside running work" not in found.message
    (tested,) = checked(
        source, path=PurePosixPath("tests/test_entry.py")
    ).findings
    assert tested.rule == found.rule


def test_a_runtime_argument_finding_can_be_waived_for_one_callback() -> None:
    source = """from std.runtime import run_async
async def first():
    return await run_async(task)
async def second():
    return await run_async(task)
"""
    waived = entry(SOURCE.as_posix(), rule="run-async-argument") + (
        'names = ["app.shell.example.first"]\n'
    )
    (found,) = checked(source, exceptions=waived).findings
    assert found.line == 5


@pytest.mark.parametrize(
    "expression",
    FrozenList((
        "path.stat()",
        "path.lstat()",
        "path.stat().st_size",
        "path.stat(follow_symlinks=False)",
    )),
)
def test_direct_metadata_reads_keep_link_and_failure_policy(
    expression: str,
) -> None:
    code = f"from pathlib import Path\ndef inspect(path: Path): return {expression}\n"
    (finding,) = checked(code).findings
    assert finding.rule == "direct-io"
    assert "path >> file_stat(follow_symlinks=False)" in finding.message
    assert "path >> file_size" in finding.message
    assert "OSError" in finding.message


@pytest.mark.parametrize(
    ("acquisition", "cleanup"),
    FrozenList((
        ("make()", "shutil.rmtree"),
        ("lock(fd, flags)", "LOCK_UN"),
        ("launch(path, argv, env)", "waitpid"),
        ("Thread(target=work).start()", "join"),
        ("start(argv)", "reap"),
        ("open(path)", "with"),
        ("connect(path)", "closing"),
    )),
)
def test_runtime_ownership_names_the_cleanup_it_must_implement(
    acquisition: str,
    cleanup: str,
) -> None:
    source = f"""\
from fcntl import flock as lock
from os import posix_spawn as launch
from sqlite3 import connect
from subprocess import Popen as start
from tempfile import mkdtemp as make
from threading import Thread
def acquire():
    return {acquisition}
"""
    (finding,) = checked(source, scope=RuleScope(role="runtime")).findings
    assert finding.rule == "acquire-in-with"
    assert cleanup in finding.message
    assert "std." not in finding.message
    assert "key.managed" not in finding.message
    assert "cannot see" in finding.message
    assert any(
        item.rule == "acquire-in-with" for item in checked(source).findings
    )


def test_read_text_guidance_preserves_the_callers_text_contract() -> None:
    source = (
        "from pathlib import Path\n"
        "def read_config(source: Path):\n"
        "    return source.read_text(encoding='utf-8')\n"
    )
    (finding,) = checked(source).findings
    assert finding.rule == "direct-io"
    assert "source >> read(str)" in finding.message
    assert "std.files.file_lines(source)" in finding.message
    assert "line endings" in finding.message
    assert "Malformed" in finding.message
    assert "OSError" in finding.message


ENTERED: Final = """\
from pathlib import Path
from std.effect import entered as acquire

def lines(source: Path):
    def opened():
        return source.open("rb")

    file = acquire(opened, catching=OSError)
    return streamed(file)
"""


@pytest.mark.parametrize(
    "use",
    FrozenList((
        "file = acquire(opened, catching=OSError)",
        "file = acquire(manager=opened, catching=OSError)",
        "file = acquire(catching=OSError, manager=opened)",
        "return acquire(opened, catching=OSError)",
    )),
)
def test_a_file_factory_owned_exclusively_by_entered(
    use: str,
) -> None:
    body = (
        ENTERED.removesuffix("    return streamed(file)\n")
        if use.startswith("return")
        else ENTERED
    )
    text = body.replace("file = acquire(opened, catching=OSError)", use)
    assert not checked(text, scope=RuleScope(role="runtime")).findings
    (read,) = checked(text).findings
    assert read.rule == "direct-io"


@pytest.mark.parametrize(
    ("before", "after"),
    FrozenList((
        ("acquire(opened,", "acquire(opened(),"),
        ("acquire(opened,", "register(opened,"),
        ("source: Path", "source: Path, acquire"),
        ("std.effect", "other"),
        ("def opened():", "def opened(arg):"),
        ("def opened():", "@registered\n    def opened():"),
        ("def opened():", "global opened\n    def opened():"),
        ("return streamed(file)", "return opened"),
        ("return streamed(file)", "return opened()"),
        ("return streamed(file)", "return lambda: opened()"),
        ("file = acquire", "cache.append(opened)\n    file = acquire"),
        ("file = acquire", "opened = other\n    file = acquire"),
        ("catching=OSError", "catching=borrow(opened)"),
        ("catching=OSError", "**options"),
        ("opened, catching=OSError", "other, catching=opened"),
    )),
)
def test_entered_does_not_cover_an_escaped_or_unresolved_factory(
    before: str,
    after: str,
) -> None:
    changed = ENTERED.replace(before, after)
    (finding,) = checked(changed, scope=RuleScope(role="runtime")).findings
    assert finding.rule == "acquire-in-with"


def test_entered_checks_the_returned_context_manager() -> None:
    source = (
        "from sqlite3 import connect\nfrom contextlib import closing\n"
        + ENTERED
    )
    transaction = source.replace('source.open("rb")', "connect(source)")
    runtime = RuleScope(role="runtime")
    (finding,) = checked(transaction, scope=runtime).findings
    assert finding.rule == "acquire-in-with"
    assert not checked(
        transaction.replace("connect(source)", "closing(connect(source))"),
        scope=runtime,
    ).findings


def test_entered_owns_only_its_returned_resource() -> None:
    source = ENTERED.replace(
        'source.open("rb")', 'open(source.open("rb").read())'
    )
    (unmanaged,) = checked(source, scope=RuleScope(role="runtime")).findings
    assert unmanaged.rule == "acquire-in-with"
    assert "pathlib.Path.open" in unmanaged.message


@pytest.mark.parametrize(
    "path", FrozenList((SOURCE, PurePosixPath("tests/test_inputs.py")))
)
@pytest.mark.parametrize(
    "statement",
    FrozenList((
        "import os, pydantic as pd",
        "from pydantic.v1 import Field as option",
        "from pydantic_core import core_schema",
        "import pydantic_core.core_schema",
    )),
)
def test_only_std_imports_validation_implementations(
    path: PurePosixPath,
    statement: str,
) -> None:
    (found,) = checked(statement, path=path).findings
    assert found.rule == "std-codecs"
    assert "std.codec.Json" in found.message
    assert not checked(
        statement, path=path, scope=RuleScope(role="runtime")
    ).findings


def test_std_validates_dynamic_input_and_relative_imports_are_local() -> None:
    text = """from .pydantic import Settings
import pydantic_tools
from std.codec import validated
def read(raw: object):
    return validated(raw, Settings)
"""
    assert not checked(text).findings


@pytest.mark.parametrize(
    "expression",
    FrozenList((
        "execute(work)",
        "rt.run(found=work)",
        "rt.run(data >> process, core_limit=1)",
        "execute < work",
        "rt.run(core_limit=1) < work",
        "rt.run_async < work",
    )),
)
def test_the_final_step_passes_work_to_the_runner(expression: str) -> None:
    text = f"from std.runtime import run as execute\nfrom std import runtime as rt\nresult = {expression}\n"
    (found,) = checked(text).findings
    assert found.rule == "run-terminal"
    assert "work > run" in found.message


def test_configuring_a_terminal_does_not_execute_the_pipeline() -> None:
    text = """from std.runtime import run as execute
def launch(data):
    return data >> process > execute(core_limit=1)
def using_callback(execute, data):
    return execute(data)
"""
    assert not checked(text).findings
    (found,) = checked(text.replace("def launch", "async def launch")).findings
    assert found.rule == "nested-effect-run"
