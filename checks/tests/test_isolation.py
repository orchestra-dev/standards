from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final

import pytest
from librarian.core.hermetic import InputEffect, Isolation, ProcessProfile
from librarian.shell.isolation import LAUNCHER, Namespace, SystemFiles
from standards_testkit.helpers import ok
from standards_testkit.shells import faked
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict

from checks.plan.declaration import (
    Finished,
    Invocation,
    MergedStreams,
    SeparateStreams,
)
from checks.runtime.isolation import ENVIRONMENT, ToolProcess, prepared_process

PROGRAM: Final = PurePosixPath("/tools/node")
ROOT: Final = PurePosixPath("/work")
REQUEST: Final = ProcessProfile(isolation=Isolation.NAMESPACES)
TOOL: Final = ToolProcess(
    namespace=Namespace(
        directory=ROOT,
        readonly=FrozenOrderedDict((
            (PROGRAM, PurePosixPath("/opt/node")),
            (ROOT, PurePosixPath("/private/files")),
        )),
        system=SystemFiles.PROCESS,
    ),
    program=PROGRAM,
    arguments=FrozenList(("check.mjs",)),
    probe=FrozenList(("--version",)),
    expected=b"v1",
    settings=FrozenOrderedDict((("HELPER", "/work/child"),)),
)
HOST: Final = Invocation(
    argv=FrozenList(("node", "check.mjs")),
    cwd="/checkout",
    env=FrozenOrderedDict((("HELPER", "/other"), ("LOCAL_SETTING", "caller"))),
    output="/logs/diagnostics",
)


def test_probe_and_check_share_program_mounts_and_environment() -> None:
    environment = ENVIRONMENT | TOOL.settings

    def probe(call: Invocation) -> Finished:
        assert call.env == environment
        assert call.argv[-2:] == (str(PROGRAM), "--version")
        assert call.output is None
        return Finished(status=0, stdout=b"v1\n")

    work = prepared_process(
        faked(probe), requested=REQUEST, host=HOST, tool=TOOL
    )
    prepared = ok(work > runtime.run)
    assert prepared.isolation is Isolation.NAMESPACES
    assert InputEffect.SUBPROCESSES in prepared.limitation.inputs
    assert InputEffect.NETWORK not in prepared.limitation.inputs
    assert prepared.invocation.env == environment
    assert prepared.invocation.output == HOST.output
    program, *_ = prepared.invocation.argv
    assert program == str(LAUNCHER)
    assert "--proc" in prepared.invocation.argv
    assert prepared.invocation.argv[-2:] == (str(PROGRAM), "check.mjs")


@pytest.mark.parametrize(
    ("host", "tool"),
    FrozenList((
        (replace(HOST, streams=MergedStreams()), TOOL),
        (replace(HOST, streams=SeparateStreams(stdin=b"text")), TOOL),
        (HOST, replace(TOOL, program=PurePosixPath("/other/node"))),
        (
            HOST,
            replace(TOOL, settings=FrozenOrderedDict((("PATH", "/local"),))),
        ),
        (HOST, None),
    )),
)
def test_uncontrolled_inputs_preserve_the_host_command_without_a_probe(
    host: Invocation,
    tool: ToolProcess | None,
) -> None:
    def unexpected(request: Invocation) -> Finished:
        raise AssertionError(request)

    work = prepared_process(
        faked(unexpected), requested=REQUEST, host=host, tool=tool
    )
    prepared = ok(work > runtime.run)
    assert prepared.invocation == host
    assert prepared.isolation is Isolation.HOST
    assert prepared.limitation.unavailable is Isolation.NAMESPACES
    assert InputEffect.ENVIRONMENT in prepared.limitation.inputs
    assert InputEffect.NETWORK in prepared.limitation.inputs
