from dataclasses import field
from functools import partial
from itertools import count
from os import pathsep
from pathlib import Path, PurePosixPath
from shutil import copytree
from typing import final
lazy from collections.abc import Callable, Iterable, Iterator

import pygit2
from checks.base.globs import declared_globs
from checks.base.sides import Files
from checks.base.values import Passed, Verdict
from checks.languages.judging import readable, undecoded
from checks.plan.declaration import Check, Finished, Invocation, Step, Tools
from checks.plan.package import (
    Loader,
    Package,
    Run,
    always_ready,
    coreless,
    untaught,
)
from checks.plan.stream import CheckLine, RunResult
from checks.runtime.adapters import offload
from checks.runtime.process import SUBPROCESSES
from checks.runtime.runner import Host, Remote, defer, run, synced
from checks.runtime.units import warmed
from librarian.core.hermetic import FixedInput, InputEffect, RunnerProfile
from librarian.core.symbols import Function
from librarian.core.tree import RepoPath, Segment
from librarian.shell import application
from librarian.shell.infrastructure.notes import LOCAL_OUTCOMES
from librarian.shell.infrastructure.outcome_notes.data import WIRE_OBSERVATION
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.effect import Effect
from std.record import record, stateful
from std.result import Err, Ok, Result
lazy from checks.base.sides import Language
lazy from checks.plan.declaration import Context
lazy from checks.plan.package import Cores, Unready
lazy from checks.plan.selection import Selection
lazy from checks.plan.skills import Formatter, Teaching
lazy from checks.plan.tools import Tool
lazy from std.schema import Malformed

from standards_testkit.fakes import Told, chosen, edited, installed
from standards_testkit.helpers import GIT, NO_ENVIRONMENT, PINS, decode_json
from standards_testkit.worktrees import commit_index, held, track

type Loaders = FrozenOrderedDict[str, Loader]


@final
@stateful
class FakeLanguage:
    declared: FrozenList[Check]
    language: Language = "python"
    folders: FrozenList[str] = field(default_factory=FrozenList)
    chain: str = "toolchain"
    made: FrozenList[Callable[[Context], Check]] = field(
        default_factory=FrozenList,
    )
    required: FrozenList[Tool] = field(default_factory=FrozenList)
    teaching: Callable[[str], Teaching] = untaught
    cores: Cores = coreless
    unready: Unready = always_ready
    formatter: Formatter | None = None

    def tools(
        self,
        _standards: str,
        /,
        *,
        project: str,
    ) -> Result[FrozenList[Tool], Malformed]:
        _ = project
        return Ok(self.required)

    def toolchain(self, context: Context) -> str:
        return f"{self.chain} with {len(context.pins.versions())} pins"

    def packages(self, _: Context, /) -> FrozenList[str]:
        return self.folders

    @defer
    def checks(self, context: Context, /) -> FrozenList[Check]:
        return self.declared + FrozenList(make(context) for make in self.made)


def write(path: Path, *, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    track(path)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def appended(text: str, *, path: Path) -> None:
    with path.open("a", encoding="utf-8") as output:
        _ = output.write(text)


def fake_run(invocation: Invocation, *, logs: Path) -> Finished:
    program, *_ = invocation.argv
    first, *_ = invocation.env.get("PATH", "").split(pathsep)
    extra = invocation.env.get("EXTRA", "")
    appended(f"{program}\n", path=logs / "calls")
    for path in edited(invocation.argv):
        appended("# edited\n", path=Path(invocation.cwd) / path)
    printed = f"{' '.join(invocation.argv)}\n{first}\n{extra}\n"
    return Finished(status=int(program == "fail"), stdout=printed.encode())


def fake_tools(logs: Path) -> Tools:
    def run(invocation: Invocation) -> Effect[Finished]:
        return offload(partial(fake_run, invocation, logs=logs))

    return Tools(run=run, locate=installed)


def controlled(recipe: str) -> RunnerProfile:
    return RunnerProfile(
        recipe=RepoPath(parts=FrozenList((Segment(recipe),))),
        inputs=FrozenOrderedDict(
            (effect, FixedInput()) for effect in InputEffect
        ),
    )


def host(tmp_path: Path, *, ceiling: int = 3600) -> Host:
    ticks = count()

    def clock() -> float:
        return float(next(ticks))

    return Host(
        interpreter="/pinned/bin",
        profile=controlled("fake-runner.txt"),
        clock=clock,
        write=partial(appended, path=tmp_path / "stdout"),
        tell=partial(appended, path=tmp_path / "stderr"),
        ceiling=ceiling,
    )


def checkout(tmp_path: Path) -> Path:
    _ = pygit2.init_repository(str(tmp_path / "home"))
    _ = pygit2.init_repository(str(tmp_path / "project"))
    write(tmp_path / "home/.python-version", text="3.15.2\n")
    write(
        tmp_path / "project/fake-runner.txt",
        text="Fixed clock and in-memory tools v1\n",
    )
    write(tmp_path / "project/app.py", text="VALUE = 1\n")
    write(tmp_path / "project/a/lib.py", text="A = 1\n")
    write(tmp_path / "project/b/lib.py", text="B = 1\n")
    (tmp_path / "logs").mkdir()
    return tmp_path


def committed(folder: Path) -> None:
    _ = commit_index(folder)


def indexed(tmp_path: Path) -> Path:
    built = checkout(tmp_path)
    committed(built / "project")
    warmed(built / "project")
    return built


def copied(template: Path, *, to: Path) -> Path:
    _ = copytree(template, to, symlinks=True, dirs_exist_ok=True)
    return to


def packaged(fake: FakeLanguage) -> Package:
    return Package(
        language=fake.language,
        files=Files(files=declared_globs(("**/*.py",)), tests=FrozenList()),
        tools=fake.tools,
        checks=fake.checks,
        toolchain=fake.toolchain,
        packages=fake.packages,
        unready=fake.unready,
        teaching=fake.teaching,
        cores=fake.cores,
        formatter=fake.formatter,
    )


def loadable(fake: FakeLanguage) -> Result[Package, Malformed]:
    return Ok(packaged(fake))


def started(
    work: Path,
    *,
    fake: FakeLanguage,
    selection: Selection | None = None,
    environment: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> Run:
    return Run(
        package=packaged(fake),
        selection=chosen(selection),
        project=work / "project",
        home=work / "home",
        pins=PINS,
        logs=work / "logs",
        tools=fake_tools(work / "logs"),
        environment=FrozenOrderedDict.of({
            "PATH": "/usr/bin",
            "XDG_CACHE_HOME": str(work / "cache"),
            **environment,
        }),
        languages=FrozenOrderedDict.of({fake.language: packaged(fake).files}),
    )


def gone(path: Path) -> str:
    text = held(path)
    path.unlink(missing_ok=True)
    return text


def told(work: Path, *, status: int) -> Told:
    *checks, last = gone(work / "stdout").splitlines()
    return Told(
        checks=FrozenList(
            decode_json(line, schema=CheckLine) for line in checks
        ),
        run=decode_json(last, schema=RunResult),
        status=status,
        stderr=gone(work / "stderr"),
    )


def run_fake(
    work: Path,
    *,
    fake: FakeLanguage | Iterable[Check],
    selection: Selection | None = None,
    ceiling: int = 3600,
    environment: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> Told:
    given = (
        fake
        if isinstance(fake, FakeLanguage)
        else FakeLanguage(declared=FrozenList(fake))
    )
    begun = started(
        work,
        fake=given,
        selection=selection,
        environment=environment,
    )
    status = synced_run(begun, kept=host(work, ceiling=ceiling))
    return told(work, status=status)


def synced_run(begun: Run, *, kept: Host) -> int:
    remote = Remote(
        folder=begun.project,
        mode=begun.selection.mode,
        environment=begun.environment,
        tools=SUBPROCESSES,
        tell=kept.tell,
    )
    return synced(remote, launch=partial(run, begun, host=kept))


def calls(work: Path) -> FrozenList[str]:
    return FrozenList(gone(work / "logs/calls").splitlines())


def texts(tree: pygit2.Tree) -> Iterator[str]:
    for entry in tree:
        match entry:
            case pygit2.Tree():
                yield from texts(entry)
            case _:
                yield entry.peel(pygit2.Blob).data.decode()


def kind_of(line: str) -> str:
    return WIRE_OBSERVATION.validate_json(line).outcome.kind


def recorded_in(folder: Path) -> FrozenList[str]:
    match pygit2.Repository(str(folder)).references.get(LOCAL_OUTCOMES):
        case None:
            return FrozenList()
        case found:
            return FrozenList(
                sorted(
                    kind_of(line)
                    for text in texts(found.peel(pygit2.Tree))
                    for line in text.splitlines()
                ),
            )


def recorded(work: Path) -> FrozenList[str]:
    return recorded_in(work / "project")


def batch(check: str, *, step: Step) -> Check:
    return Check(name=check, run=step, checkers=FrozenList())


@defer
def read_check(path: PurePosixPath, context: Context) -> Verdict:
    match readable(context.project, path=path):
        case Err(error):
            return undecoded(context, check="read", error=error)
        case _:
            return Verdict(status=Passed())


@final
@record
class Entered:
    co_filename: str
    co_name: str
    co_firstlineno: int


@final
@record
class Trace:
    path: Path
    test: str
    source: Path
    function: str


def entered(
    library: application.Librarian,
    *,
    path: Path,
    name: str,
) -> Entered:
    relative = path.relative_to(library.checkout.root).as_posix()
    for item in library.symbols(relative):
        match item:
            case Function() if str(item.id.qualname) == name:
                return Entered(
                    co_filename=str(path),
                    co_name=name,
                    co_firstlineno=item.span.start.line,
                )
            case _:
                pass
    message = f"no function {relative}::{name} to record"
    raise ValueError(message)


def traced(
    library: application.Librarian,
    *,
    trace: Trace,
) -> application.CaseRun:
    test = entered(library, path=trace.path, name=trace.test)
    source = entered(library, path=trace.source, name=trace.function)
    return application.CaseRun(
        path=trace.path,
        test=trace.test,
        case=None,
        codes=FrozenList((test, source)),
        opened=FrozenOrderedSet(),
    )


def module_trace(path: Path) -> application.ModuleRun:
    module = Entered(
        co_filename=str(path), co_name="<module>", co_firstlineno=1
    )
    return application.ModuleRun(
        path=path, codes=FrozenList((module,)), opened=FrozenOrderedSet()
    )


def record_calls(project: Path, *, traces: Iterable[Trace]) -> None:
    library = application.Librarian.at(project, environment=GIT)
    if library is None:
        message = f"no checkout at {project} to record"
        raise ValueError(message)
    cases = FrozenList(traced(library, trace=trace) for trace in traces)
    if not cases:
        message = "a test recording needs at least one case"
        raise ValueError(message)
    modules = FrozenList(module_trace(case.path) for case in cases)
    runs = application.SessionRuns(modules=modules, cases=cases)
    found = application.recorded(library, runs=runs)
    if found.unrecorded or len(found.recordings) != len(cases):
        locations = ", ".join(
            f"{code.co_filename}:{code.co_firstlineno} ({code.co_name})"
            for case in cases
            for code in case.codes
        )
        message = f"incomplete recording for {locations}"
        raise ValueError(message)
    library.graph.record("fixture", recordings=found.recordings)
    application.share_run(library, run="fixture")
