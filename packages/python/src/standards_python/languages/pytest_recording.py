from itertools import chain
from os import environ
from pathlib import Path
lazy from collections.abc import Generator, Iterable

import pytest
from librarian.shell.application import Librarian
from librarian.shell.interfaces.recorder import RUN_ENV
from pydantic import TypeAdapter
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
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
) -> FrozenOrderedDict[str, FrozenList[str]]:
    return FrozenOrderedDict(
        (
            case_node_id(case, prefix=prefix),
            FrozenList(
                str(symbol)
                for symbol in FrozenOrderedSet(
                    chain(recording.module.symbols, case.symbols)
                )
            ),
        )
        for recording in recordings
        for case in recording.cases
    )


def written(session: pytest.Session, *, path: Path, run: str) -> None:
    librarian = Librarian.at(session.config.rootpath, environment=environ)
    if librarian is None:
        return
    relative = librarian.checkout.relative(session.config.rootpath)
    prefix = f"{relative.rstrip('/')}/" if relative else ""
    cases = recorded_cases(librarian.graph.shared_of(run), prefix=prefix)
    collected = FrozenOrderedSet(item.nodeid for item in session.items)
    if len(cases) != len(session.items) or FrozenOrderedSet(cases) != collected:
        return
    profile: object = session.config.getoption(
        "hypothesis_profile", default=None
    )
    if profile is not None and not isinstance(profile, str):
        return
    document = TestRecording(
        version=RECORDING_VERSION,
        profile=profile,
        cases=cases,
    )
    try:
        _ = path.write_bytes(TypeAdapter(TestRecording).dump_json(document))
    except OSError, TypeError, ValueError:
        return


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
