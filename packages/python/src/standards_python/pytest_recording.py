from dataclasses import replace
from functools import partial
from itertools import chain
from os import environ
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import pytest
import std.files
from librarian.shell.application import (
    Librarian,
    SessionRuns,
    recorded,
    share_run,
)
from librarian.shell.interfaces.recorder import start_recording
from pydantic import TypeAdapter
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record, stateful
from std.result import catching, raised
from std.runtime import run
lazy from librarian.core.recordings import CaseRecording, Recording, Unrecorded
lazy from librarian.shell.application import CaseRun, Code, ModuleRun

from standards_python.languages.pytest_recording_data import (
    RECORDING_CHECKOUT,
    RECORDING_OUTPUT,
    RECORDING_TREE,
    RECORDING_VERSION,
    TestRecording,
)

COLLECTED: Final = pytest.StashKey[FrozenOrderedSet[str]]()


@final
@record
class LocatedCode:
    co_filename: str
    co_name: str
    co_firstlineno: int


@final
@stateful
class RecordedTree:
    root: Path
    checkout: Path

    def path(self, path: Path) -> Path:
        return (
            self.checkout / path.relative_to(self.root)
            if path.is_relative_to(self.root)
            else path
        )

    def code(self, code: Code) -> LocatedCode:
        file = self.path(Path(code.co_filename))
        return LocatedCode(
            co_filename=str(file),
            co_name=code.co_name,
            co_firstlineno=code.co_firstlineno,
        )

    def located[T: CaseRun | ModuleRun](self, entry: T) -> T:
        return replace(
            entry,
            path=self.path(entry.path),
            codes=FrozenList(self.code(code) for code in entry.codes),
            opened=FrozenOrderedSet(self.path(path) for path in entry.opened),
        )


def save(
    runs: SessionRuns,
    *,
    tree: RecordedTree,
    librarian: Librarian,
    config: pytest.Config,
    output: Path,
) -> FrozenList[Unrecorded]:
    located = SessionRuns(
        modules=FrozenList(map(tree.located, runs.modules)),
        cases=FrozenList(map(tree.located, runs.cases)),
    )
    found = recorded(librarian, runs=located)
    run = output.parent.name
    librarian.graph.record(run, recordings=found.recordings)
    share_run(librarian, run=run)
    project = config.rootpath.relative_to(tree.root)
    prefix = "" if project == Path() else f"{project.as_posix()}/"
    cases = FrozenOrderedDict(recorded_cases(found.recordings, prefix=prefix))
    profile: object = config.getoption("hypothesis_profile", default=None)
    if not found.unrecorded and FrozenOrderedSet(cases) == config.stash.get(
        COLLECTED, None
    ):
        _ = write_recording(
            output,
            document=TestRecording(
                version=RECORDING_VERSION,
                profile=profile if isinstance(profile, str) else None,
                cases=cases,
            ),
        )
    return found.unrecorded


def case_node_id(case: CaseRecording, *, prefix: str) -> str:
    path = str(case.test.path).removeprefix(prefix)
    node = "::".join((path, *case.test.qualname.parts))
    return f"{node}[{case.case}]" if case.case is not None else node


def recorded_cases(
    recordings: Iterable[Recording],
    *,
    prefix: str,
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
            (
                TypeAdapter(TestRecording).dump_json(document)
                >> std.files.write(bytes)
                >> path
            ),
            core_limit=1,
        )
    )


def pytest_configure(config: pytest.Config) -> None:
    match (
        environ.get(RECORDING_CHECKOUT),
        environ.get(RECORDING_TREE),
        environ.get(RECORDING_OUTPUT),
    ):
        case (str() as checkout, str() as root, str() as output):
            pass
        case _:
            return
    tree = RecordedTree(root=Path(root), checkout=Path(checkout))
    librarian = Librarian.at(tree.checkout, environment=environ)
    if librarian is None:
        return
    save_recording = partial(
        save,
        tree=tree,
        librarian=librarian,
        config=config,
        output=Path(output),
    )
    start_recording(
        config,
        save=save_recording,
    )


def pytest_collection_finish(session: pytest.Session) -> None:
    _ = session.config.stash.setdefault(
        COLLECTED, FrozenOrderedSet(item.nodeid for item in session.items)
    )
