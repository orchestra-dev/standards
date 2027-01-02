from functools import partial
from itertools import count
from os import pathsep
from pathlib import Path, PurePosixPath
from shutil import copytree
from typing import Never
lazy from collections.abc import Callable, Iterable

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
from checks.runtime.process import SUBPROCESSES
from checks.runtime.runner import Host, Remote, run, synced
from checks.runtime.units import warmed
from librarian.core import outcomes
from librarian.core.hermetic import FixedInput, InputEffect, RunnerProfile
from librarian.core.session_runs import CaseRun, Code, ModuleRun, SessionRuns
from librarian.core.symbols import Function
from librarian.core.tree import RepoPath, Segment
from librarian.shell import application
from librarian.shell.results import local_outcomes
from std import blocking, runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.effect import Effect, Steps, collected, do
from std.record import field, record, stateful
from std.result import Err, Ok, Result, raised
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

    def checks(self, context: Context, /) -> Effect[FrozenList[Check]]:
        return context >> blocking.step(self.made_for)

    def made_for(self, context: Context, /) -> FrozenList[Check]:
        return self.declared + FrozenList.of(
            make(context) for make in self.made
        )


def write(path: Path, *, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    track(path)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def appended(text: str, *, path: Path) -> None:
    with path.open("a", encoding="utf-8") as output:
        _ = output.write(text)


@blocking.step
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
        return invocation >> fake_run(logs=logs)

    return Tools(run=run, locate=installed)


def controlled(recipe: str) -> RunnerProfile:
    return RunnerProfile(
        recipe=RepoPath(parts=FrozenList(Segment(recipe))),
        inputs=FrozenOrderedDict.of_pairs(
            (effect, FixedInput()) for effect in InputEffect
        ),
    )


def host(tmp_path: Path) -> Host:
    ticks = count()

    def clock() -> float:
        return float(next(ticks))

    return Host(
        interpreter="/pinned/bin",
        profile=controlled("fake-runner.txt"),
        clock=clock,
        write=partial(appended, path=tmp_path / "stdout"),
        tell=partial(appended, path=tmp_path / "stderr"),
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
    raised(warmed(built / "project") > runtime.run(core_limit=1))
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
        checks=FrozenList.of(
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
    environment: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> Told:
    given = (
        fake
        if isinstance(fake, FakeLanguage)
        else FakeLanguage(declared=FrozenList.of(fake))
    )
    begun = started(
        work,
        fake=given,
        selection=selection,
        environment=environment,
    )
    status = synced_run(begun, kept=host(work))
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
    return FrozenList.of(gone(work / "logs/calls").splitlines())


def recorded_in(folder: Path) -> FrozenList[str]:
    repo = pygit2.Repository(str(folder))
    return FrozenList.of(
        sorted(
            "passed" if isinstance(outcome, outcomes.Passed) else "failed"
            for outcome in local_outcomes(repo)
        )
    )


def recorded(work: Path) -> FrozenList[str]:
    return recorded_in(work / "project")


def batch(check: str, *, step: Step) -> Check:
    return Check(name=check, run=step, checkers=FrozenList())


@do
def read_check(path: PurePosixPath, context: Context) -> Steps[Verdict, Never]:
    match readable(context.project, path=path):
        case Err(error):
            failure = yield from (
                context >> undecoded(check="read", error=error)
            )
            return failure
        case _:
            return Verdict(status=Passed())


@record
class Trace:
    path: Path
    test: str
    source: Path
    function: str


@do
def entered(
    library: application.Librarian,
    *,
    path: Path,
    name: str,
) -> Steps[Code, Never]:
    relative = path.relative_to(library.checkout.root).as_posix()
    found = yield from library.symbols(relative)
    for item in found:
        match item:
            case Function() if str(item.id.qualname) == name:
                return Code(
                    co_filename=str(path),
                    co_name=name,
                    co_firstlineno=item.span.start.line,
                )
            case _:
                pass
    message = f"no function {relative}::{name} to record"
    raise ValueError(message)


@do
def traced(
    library: application.Librarian,
    *,
    trace: Trace,
) -> Steps[CaseRun, Never]:
    test = yield from entered(library, path=trace.path, name=trace.test)
    source = yield from entered(library, path=trace.source, name=trace.function)
    return CaseRun(
        path=trace.path,
        test=trace.test,
        case=None,
        codes=FrozenList(test, source),
        opened=FrozenOrderedSet(),
    )


def module_trace(path: Path) -> ModuleRun:
    module = Code(co_filename=str(path), co_name="<module>", co_firstlineno=1)
    return ModuleRun(
        path=path, codes=FrozenList(module), opened=FrozenOrderedSet()
    )


@do
def record_calls(
    project: Path,
    *,
    traces: Iterable[Trace],
) -> Steps[None, OSError]:
    library = yield from application.Librarian.at(project, environment=GIT)
    if library is None:
        message = f"no checkout at {project} to record"
        raise ValueError(message)
    cases = yield from collected(
        traced(library, trace=trace) for trace in traces
    )
    if not cases:
        message = "a test recording needs at least one case"
        raise ValueError(message)
    modules = FrozenList.of(module_trace(case.path) for case in cases)
    runs = SessionRuns(modules=modules, cases=cases)
    found = yield from application.recorded(library, runs=runs)
    if found.unrecorded or len(found.recordings) != len(cases):
        locations = ", ".join(
            f"{code.co_filename}:{code.co_firstlineno} ({code.co_name})"
            for case in cases
            for code in case.codes
        )
        message = f"incomplete recording for {locations}"
        raise ValueError(message)
    application.record_run(library, run="fixture", recordings=found.recordings)
