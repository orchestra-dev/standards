from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.values import Outcome
from standards_testkit.helpers import entry, load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.banned import FULL_PROJECT, RuleScope, run

SOURCE: Final = PurePosixPath("src/app/shell/bridge.py")
RULE: Final = "asyncio-to-thread"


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
        standard=FrozenList(("asyncio",)),
        scope=scope,
    )


@pytest.mark.parametrize(
    "text",
    FrozenList((
        "from asyncio import to_thread",
        "from asyncio.threads import to_thread as invoke",
        "from asyncio import sleep, to_thread as dispatch\ndispatch(job)",
        "def defer():\n    from asyncio import to_thread\n    return to_thread",
    )),
)
def test_the_import_alone_establishes_the_boundary(text: str) -> None:
    (finding,) = checked(text).findings
    assert finding.rule == RULE
    assert "std.files" in finding.message
    assert "adapter" in finding.message


@pytest.mark.parametrize(
    ("header", "expression"),
    FrozenList((
        ("import asyncio", "asyncio.to_thread(job)"),
        ("import asyncio as aio", "aio.to_thread"),
        ("import asyncio.threads", "asyncio.threads.to_thread(job)"),
        ("import asyncio.threads as threads", "threads.to_thread"),
        ("from asyncio import threads as th", "th.to_thread(job)"),
    )),
)
def test_qualified_dispatch_includes_references(
    header: str,
    expression: str,
) -> None:
    text = f"{header}\nasync def run(job):\n    return {expression}\n"
    (finding,) = checked(text).findings
    assert (finding.rule, finding.line) == (RULE, 3)


def test_an_import_alias_can_be_shadowed_in_an_inner_scope() -> None:
    text = """\
import asyncio as aio
from .asyncio import to_thread as local
from vendor import to_thread
from std.files import read

def fetch(path):
    return path >> read(str)

def convert(aio):
    return aio.to_thread(job)

def custom():
    import vendor as aio
    return aio.to_thread(job)

work = lambda aio: aio.to_thread(job)
"""
    assert not checked(text).findings


def test_import_guidance_only_changes_for_the_forbidden_operation() -> None:
    text = "import asyncio\ncallbacks = asyncio.to_thread, asyncio.sleep\n"
    found = checked(text)
    assert FrozenList(finding.rule for finding in found.findings) == (
        "import-the-name",
        RULE,
    )


@pytest.mark.parametrize(
    "path",
    FrozenList((
        PurePosixPath("src/app/launch.pyw"),
        PurePosixPath("tests/test_bridge.py"),
        PurePosixPath("conftest.py"),
    )),
)
def test_only_the_runtime_role_owns_dispatch(path: PurePosixPath) -> None:
    text = "import asyncio\ninvoke = asyncio.to_thread\n"
    (finding,) = checked(text, path=path).findings
    assert finding.rule == RULE
    runtime = RuleScope(role="runtime")
    (remaining,) = checked(text, path=path, scope=runtime).findings
    assert remaining.rule == "import-the-name"
    assert not checked(
        "from asyncio import to_thread", path=path, scope=runtime
    ).findings


def test_a_temporary_adapter_exception_follows_one_name() -> None:
    text = """\
import asyncio
async def adapter(job):
    return await asyncio.to_thread(job)
"""
    exceptions = entry(SOURCE.as_posix(), rule=RULE) + (
        'names = ["app.shell.bridge.adapter"]\n'
    )
    assert not checked(text, exceptions=exceptions).findings
    extra = text + "dispatch = asyncio.to_thread\n"
    (finding,) = checked(extra, exceptions=exceptions).findings
    assert (finding.rule, finding.line) == (RULE, 4)
    removed = checked("import asyncio\n", exceptions=exceptions)
    assert removed.findings


def test_dedicated_effects_and_bound_sdk_calls_keep_their_scheduler() -> None:
    text = """\
from functools import partial
from std import blocking
from std.files import read
from std.stream import step

@step
def snapshot(folder):
    return blocking.call(partial(worktree, folder), catching=OSError)

def inputs(path):
    return path >> read(bytes)

def name(item):
    return item.name

def vendor_only(vendor):
    return vendor.to_thread(job)
"""
    assert not checked(text).findings
