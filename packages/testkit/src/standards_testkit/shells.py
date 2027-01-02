import os
import sys
from os import defpath
from pathlib import Path
from typing import Final
lazy from collections.abc import Callable, Iterator

from checks.base.exceptions import EXCEPTIONS
from checks.base.values import Verdict
from checks.plan.declaration import NO_TOOLS, Context, Finished, Locate, Tools
from checks.plan.host import Shell
from checks.runtime.adapters import completed
from checks.runtime.git import worktree
from checks.runtime.package import languages
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSet,
)
from std.effect import Effect, settled
from std.result import Ok
lazy from checks.plan.declaration import Check, Invocation, ProgramLookup
lazy from checks.plan.package import Loader
lazy from librarian.core.hermetic import RunnerProfile

from standards_testkit.contexts import LogsLocation, logs_of
from standards_testkit.helpers import (
    LANGUAGES,
    NO_ENVIRONMENT,
    PINS,
    STANDARDS,
    git_environment,
    ok,
)
from standards_testkit.verdicts import ran
from standards_testkit.worktrees import commit_index, held, tracked_project

CALLS: Final = "calls"

type Faked = Callable[[Invocation], Finished]


def located(*missing: str) -> Locate:
    def locate(lookup: ProgramLookup) -> str | None:
        return None if lookup.program in missing else lookup.program

    return locate


def cache_at(folder: Path) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({"XDG_CACHE_HOME": str(folder)})


def faked(run: Faked, *missing: str) -> Tools:
    def execute(request: Invocation) -> Effect[Finished]:
        return settled(Ok(request)) >> run

    return Tools(run=execute, locate=located(*missing))


def printed(text: str = "", *, status: int = 0) -> Faked:
    def run(_: Invocation) -> Finished:
        return Finished(status=status, stderr=text.encode())

    return run


VERSION_LINE: Final = " ".join(PINS.versions().values())
PINNED: Final = printed(VERSION_LINE)
AT_PINS: Final = faked(PINNED)


def context(
    project: Path,
    *,
    logs: Path | None = None,
    tools: Tools = NO_TOOLS,
    environment: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> Context:
    kept = logs_of(
        project,
        logs=logs,
        location=(
            LogsLocation.BESIDE_PROJECT
            if (project.parent / "logs").is_dir()
            else LogsLocation.BESIDE_WORKSPACE
        ),
    )
    return Context(
        project=project,
        standards=STANDARDS,
        pins=PINS,
        snapshot=worktree(project),
        logs=kept,
        tools=tools,
        environment=FrozenOrderedDict.of_pairs(environment.items()),
        languages=LANGUAGES,
    )


def shell[L: Loader](
    folder: Path,
    *,
    tools: Tools = AT_PINS,
    known: OrderedMapping[str, L] | None = None,
    profile: RunnerProfile | None = None,
    environment: OrderedMapping[str, str] = NO_ENVIRONMENT,
) -> Shell:
    temp = FrozenOrderedDict.of({"TMPDIR": str(folder.parent)})

    def clock() -> float:
        return 0.0

    return Shell(
        folder=folder,
        profile=profile,
        environment=temp | FrozenOrderedDict.of(environment),
        tools=tools,
        home=STANDARDS,
        languages=FrozenOrderedDict[str, Loader].of_pairs(known.items())
        if known is not None
        else FrozenOrderedDict.of(languages()),
        clock=clock,
        write=sys.stdout.write,
        tell=sys.stderr.write,
    )


def log(given: Context, *, check: str) -> str:
    output: Path = given.logs / f"{check}.log"
    return output.read_text(encoding="utf-8")


def recorded(project: Path, *, name: str) -> FrozenList[str]:
    return FrozenList.of(held(project.parent / name).splitlines())


def calls(project: Path) -> FrozenList[str]:
    return recorded(project, name=CALLS)


def real(project: Path, *, tools: Tools) -> Context:
    logs = project.parent / "logs"
    logs.mkdir(exist_ok=True)
    return context(
        project,
        logs=logs,
        tools=tools,
        environment=FrozenOrderedDict.of({
            **os.environ,
            **git_environment(os.environ.get("PATH", defpath)),
        }),
    )


def declared(language: str, *, check: str, given: Context) -> Check:
    [load] = (found for name, found in languages().items() if name == language)
    package = ok(load())
    [found] = (
        step for step in completed(package.checks(given)) if step.name == check
    )
    return found


def checked(language: str, *, check: str, given: Context) -> Verdict:
    return ran(declared(language, check=check, given=given), given=given)


def reported_findings(
    language: str,
    *,
    root: Path,
    files: OrderedMapping[str, str],
    rules: OrderedSet[str],
    tools: Tools,
) -> Iterator[str]:
    project = tracked_project(root, files=files)
    verdict = checked(language, check="rules", given=real(project, tools=tools))
    return (
        f"{found.path}:{found.line}: {found.rule}"
        for found in verdict.findings
        if found.rule in rules or found.path == EXCEPTIONS
    )


def committed(folder: Path, *, files: OrderedMapping[str, str]) -> str:
    _ = tracked_project(folder, files=files)
    return commit_index(folder)
