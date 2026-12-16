from itertools import chain
from os import environ
from pathlib import Path
lazy from collections.abc import Generator, Iterable, Iterator

import pytest
from librarian.shell.application import Librarian
from librarian.shell.interfaces.recorder import RUN_ENV
from pydantic import TypeAdapter
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.files import write_bytes
from std.result import catching, raised
from std.runtime import run
lazy from librarian.core.recordings import CaseRecording, Recording

from standards_python.languages.pytest_recording_data import (
    RECORDING_OUTPUT,
    RECORDING_VERSION,
    TestRecording,
)


def case_node_id(case: CaseRecording, *, prefix: str) -> str:
    path = str(case.test.path).removeprefix(prefix)
    node = "::".join((path, *case.test.qualname.parts))
    return f"{node}[{case.case}]" if case.case is not None else node


def recorded_cases(
    recordings: Iterable[Recording], *, prefix: str
) -> Iterator[tuple[str, FrozenList[str]]]:
    for recording in recordings:
        for case in recording.cases:
            symbols = FrozenOrderedSet(
                chain(recording.module.symbols, case.symbols)
            )
            yield (
                case_node_id(case, prefix=prefix),
                FrozenList(map(str, symbols)),
            )


@catching(OSError, TypeError, ValueError)
def write_recording(path: Path, *, document: TestRecording) -> None:
    raised(
        run(
            write_bytes(path, TypeAdapter(TestRecording).dump_json(document)),
            core_limit=1,
        )
    )


def written(session: pytest.Session, *, path: Path, run: str) -> None:
    librarian = Librarian.at(session.config.rootpath, environment=environ)
    if librarian is None:
        return
    relative = librarian.checkout.relative(session.config.rootpath)
    prefix = f"{relative.rstrip('/')}/" if relative else ""
    recordings = librarian.graph.shared_of(run)
    cases = FrozenOrderedDict(recorded_cases(recordings, prefix=prefix))
    collected = FrozenOrderedSet(item.nodeid for item in session.items)
    if len(cases) != len(session.items) or FrozenOrderedSet(cases) != collected:
        return
    profile: object = session.config.getoption(
        "hypothesis_profile", default=None
    )
    match profile:
        case str() | None:
            pass
        case _:
            return
    document = TestRecording(
        version=RECORDING_VERSION,
        profile=profile,
        cases=cases,
    )
    _ = write_recording(path, document=document)


@pytest.hookimpl(wrapper=True)
def pytest_sessionfinish(
    session: pytest.Session, exitstatus: int
) -> Generator[None]:
    yield
    if (
        exitstatus == 0
        and (path := environ.get(RECORDING_OUTPUT))
        and (run := environ.get(RUN_ENV))
    ):
        written(session, path=Path(path), run=run)
