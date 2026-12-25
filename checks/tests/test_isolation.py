from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from librarian.core.hermetic import InputEffect, Isolation, ProcessProfile
from librarian.shell.isolation import LAUNCHER
from librarian.shell.process_inputs import (
    InputTree,
    ProcessInputs,
    process_inputs,
)
from standards_testkit.helpers import ok
from standards_testkit.shells import faked
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedMapping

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
HOST: Final = Invocation(
    argv=FrozenList(("node", "check.mjs")),
    cwd="/checkout",
    env=FrozenOrderedDict((("HELPER", "/other"), ("LOCAL_SETTING", "caller"))),
    output="/logs/diagnostics",
)


def staged(
    folder: Path,
    *,
    settings: OrderedMapping[str, str],
) -> ToolProcess:
    binary = folder / "runtime"
    _ = binary.write_bytes(b"runtime")
    binary.chmod(0o700)
    inputs = ProcessInputs(
        directory=ROOT,
        readonly=FrozenOrderedDict((
            (PROGRAM, binary),
            (ROOT, InputTree(root=folder)),
        )),
        program=PROGRAM,
        arguments=FrozenList(("check.mjs",)),
        environment=ENVIRONMENT | settings,
    )
    work = process_inputs(inputs, folder=folder / "private")
    snapshot = ok(work > runtime.run)
    assert snapshot is not None
    return ToolProcess(
        captured=snapshot,
        probe=FrozenList(("--version",)),
        expected=b"v1",
    )


def test_probe_and_check_share_program_mounts_and_environment(
    tmp_path: Path,
) -> None:
    settings = FrozenOrderedDict[str, str]((("HELPER", "/work/child"),))
    environment = ENVIRONMENT | settings
    tool = staged(tmp_path, settings=settings)

    def probe(call: Invocation) -> Finished:
        assert call.env == environment
        assert call.argv[-2:] == (str(PROGRAM), "--version")
        assert call.output is None
        return Finished(status=0, stdout=b"v1\n")

    work = prepared_process(
        faked(probe), requested=REQUEST, host=HOST, tool=tool
    )
    prepared = ok(work > runtime.run)
    assert prepared.isolation is Isolation.NAMESPACES
    assert prepared.dependencies == tool.captured.evidence
    assert InputEffect.SUBPROCESSES in prepared.limitation.inputs
    assert InputEffect.NETWORK not in prepared.limitation.inputs
    assert InputEffect.NATIVE_INPUTS not in prepared.limitation.inputs
    assert prepared.invocation.env == environment
    assert prepared.invocation.output == HOST.output
    program, *_ = prepared.invocation.argv
    assert program == str(LAUNCHER)
    assert "--proc" not in prepared.invocation.argv
    assert prepared.invocation.argv[-2:] == (str(PROGRAM), "check.mjs")


@pytest.mark.parametrize(
    ("host", "settings"),
    FrozenList((
        (replace(HOST, streams=MergedStreams()), FrozenOrderedDict[str, str]()),
        (
            replace(HOST, streams=SeparateStreams(stdin=b"text")),
            FrozenOrderedDict[str, str](),
        ),
        (HOST, FrozenOrderedDict[str, str]((("PATH", "/local"),))),
        (HOST, None),
    )),
)
def test_uncontrolled_inputs_preserve_the_host_command_without_a_probe(
    tmp_path: Path,
    host: Invocation,
    settings: OrderedMapping[str, str] | None,
) -> None:
    def unexpected(request: Invocation) -> Finished:
        raise AssertionError(request)

    tool = staged(tmp_path, settings=settings) if settings is not None else None
    work = prepared_process(
        faked(unexpected), requested=REQUEST, host=host, tool=tool
    )
    prepared = ok(work > runtime.run)
    assert prepared.invocation == host
    assert prepared.isolation is Isolation.HOST
    assert prepared.dependencies is None
    assert prepared.limitation.unavailable is Isolation.NAMESPACES
    assert InputEffect.ENVIRONMENT in prepared.limitation.inputs
    assert InputEffect.NETWORK in prepared.limitation.inputs
