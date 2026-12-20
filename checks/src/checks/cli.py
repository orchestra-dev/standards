import os
import sys
from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Final, Literal, final
lazy from collections.abc import Callable, Generator, Iterable, Iterator

from librarian.shell.infrastructure.outcome_notes.plans import (
    OutcomePlan,
    attest_plan,
    plan_json,
)
from pygit2 import GitError
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Ok, Steps, catching, collected, do
lazy from std.result import Result

import checks.plan.parts
from checks.base.exceptions import ratcheted
from checks.base.git_index import project_entries
from checks.base.stale import issue_line
from checks.base.values import Passed, reason_of, status_name
from checks.languages import skills
from checks.languages.documentation import generate
from checks.languages.judging import exceptions_at, parent_exceptions_at
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Context
from checks.plan.parts import failures
from checks.plan.selection import Selection, stages_of
from checks.plan.tools import probed, unused_pins
from checks.runtime import (
    baselines,
    exploration,
    notes,
    queue_evidence,
    queue_proof,
    runner,
)
from checks.runtime.fixing import fixes
from checks.runtime.forks import ALONE, UNFINISHED, concurrently
from checks.runtime.git import repository, worktree
from checks.runtime.installed_tools import (
    RUNTIME,
    interpreter,
    read_pins,
    selected,
    standards,
    unpinned,
)
from checks.runtime.keying import Input, test_inputs_of
from checks.runtime.outcome_plan import clean_commit
from checks.runtime.outcome_publication import (
    publication_at,
    publishing,
    scoped_run,
    staged_at,
)
from checks.runtime.package import Loader, Package, Run, languages
from checks.runtime.process import SUBPROCESSES
from checks.runtime.queue_proof import ProofMode
from checks.runtime.runner import (
    Host,
    Remote,
    Sharing,
    plan_keys,
    run_prepared,
    synced,
)
from checks.runtime.schemas import decode_parts
from checks.runtime.shell import Shell
from checks.runtime.temp import TMPDIR, base_of, logs_in, owned
from checks.runtime.units import Warmup, warmed
lazy from checks.base.pins import Pins
lazy from checks.base.sides import Files
lazy from checks.plan.parts import Part, Parts
lazy from checks.plan.selection import CommandMode, Mode, RunScope, Stage
lazy from checks.runtime.fixing import Fixed
lazy from checks.runtime.forks import Task
lazy from checks.runtime.notes import Failure
lazy from checks.runtime.queue_proof import Proof
lazy from checks.runtime.runner import Conclude, Prepared

type Verb = (
    CommandMode
    | Literal[
        "fix",
        "skills",
        "outcome-plan",
        "explore",
        "generate",
    ]
)


def told(text: str) -> None:
    _ = sys.stdout.write(text)
    _ = sys.stdout.flush()


def complain(lines: Iterable[str]) -> None:
    _ = sys.stderr.write("".join(f"{line}\n" for line in lines))


def host(shell: Shell, *, pins: Pins) -> Host:
    return Host(
        interpreter=interpreter(shell, pins=pins),
        clock=shell.clock,
        write=shell.write,
        tell=shell.tell,
    )


def unready(ready: Prepared, *, shell: Shell) -> str | None:
    session = ready.session
    started = session.run
    selection = started.selection
    if selection.mode == "verify":
        return None
    home = started.home
    found = started.package
    match found.tools(home.as_posix(), project=started.project.as_posix()):
        case Err(error):
            return error.message
        case returned:
            tools_declared = returned.value
    unused = unused_pins(
        selection,
        checks=session.declared.checks,
        commands=ready.project.command_checks.entries,
    )
    tools = probed(selection.mode, tools=tools_declared, unused=unused)
    return unpinned(
        replace(shell, folder=started.project),
        tools=(*RUNTIME, *tools),
        pins=started.pins,
        home=home,
    ) or found.unready(home.as_posix(), pins=started.pins)


def blocked(ready: Prepared, *, part: Part, shell: Shell) -> bool:
    message = unready(ready, shell=shell)
    if message is None:
        return False
    _ = shell.tell(f"{part.path}: {message}\n")
    return True


def files_of(
    loaders: OrderedMapping[str, Loader],
) -> Iterator[tuple[str, Files]]:
    return (
        (name, found.value.files)
        for name, load in loaders.items()
        if isinstance(found := load(), Ok)
    )


def logs_name(part: Part) -> str:
    return str(part.path).replace("/", "-") if part.path.parts else "root"


def started_run(
    found: Package,
    *,
    part: Part,
    selection: Selection,
    shell: Shell,
    pins: Pins,
) -> Run:
    project: Path = shell.folder / part.path
    return Run(
        package=found,
        selection=selection,
        project=project.resolve(),
        home=shell.home,
        pins=pins,
        logs=logs_in(shell.root, name=logs_name(part)),
        tools=shell.tools,
        environment=shell.environment,
        languages=FrozenOrderedDict(files_of(shell.languages)),
        test_env=part.test_env,
        test_file_variables=part.test_file_variables,
        test_trees=part.test_trees,
    )


def launched(
    found: Package,
    *,
    part: Part,
    selection: Selection,
    shell: Shell,
    pins: Pins,
) -> int:
    started = started_run(
        found,
        part=part,
        selection=selection,
        shell=shell,
        pins=pins,
    )
    ready = runner.prepared(started, host=host(shell, pins=pins))
    if blocked(ready, part=part, shell=shell):
        return 2
    return run_prepared(ready, unfetched=shell.unfetched)


def package_at(part: Part, *, shell: Shell) -> Package | None:
    match shell.languages.get(part.language):
        case None:
            _ = shell.tell(
                f"{part.path}: no language package {part.language}\n",
            )
            return None
        case load:
            match load():
                case Err(error):
                    _ = shell.tell(f"{part.path}: {error.message}\n")
                    return None
                case returned:
                    return returned.value


def checked(
    part: Part,
    *,
    selection: Selection,
    shell: Shell,
    pins: Pins,
) -> int:
    found = package_at(part, shell=shell)
    if found is None:
        return 2
    return launched(
        found,
        part=part,
        selection=selection,
        shell=shell,
        pins=pins,
    )


def fix_lines(part: Part, *, done: Fixed) -> FrozenList[str]:
    status = done.verdict.status
    reason = reason_of(status)
    stated = (reason.text, reason.fix) if reason is not None else ()
    told = "; ".join(text for text in (*stated, done.log) if text)
    return FrozenList((
        *(f"{part.path}: {done.check} changed {path}" for path in done.changed),
        *(
            ()
            if isinstance(status, Passed)
            else (f"{part.path}: {done.check} {status_name(status)}: {told}",)
        ),
    ))


def part_fixed(part: Part, *, shell: Shell, pins: Pins) -> int:
    found = package_at(part, shell=shell)
    if found is None:
        return 2
    selection = Selection(mode="run", checks=part.checks or None)
    started = started_run(
        found,
        part=part,
        selection=selection,
        shell=shell,
        pins=pins,
    )
    ready = runner.prepared(started, host=host(shell, pins=pins))
    if blocked(ready, part=part, shell=shell):
        return 2
    done = fixes(ready)
    for line in (line for each in done for line in fix_lines(part, done=each)):
        _ = shell.write(f"{line}\n")
    return max(
        (int(not isinstance(each.verdict.status, Passed)) for each in done),
        default=0,
    )


def fixed(shell: Shell, *, given: OrderedSequence[str]) -> int:
    parts = declared_parts(shell, given=given)
    if parts is None:
        return 2
    pins = pinned("fix", shell=shell)
    if pins is not None:
        placed = replace(shell, environment=shell.environment | selected(pins))
        others = FrozenList(part for part in parts if part.path.parts)
        roots = FrozenList(part for part in parts if not part.path.parts)
        return max(
            (
                part_fixed(part, shell=placed, pins=pins)
                for part in (*others, *roots)
            ),
            default=0,
        )
    return 2


def read_parts(shell: Shell) -> Parts | None:
    path: Path = shell.folder / CHECKS_TOML
    text = path.read_text(encoding="utf-8") if path.is_file() else None
    found = checks.plan.parts.load(
        decode_parts(text) if text is not None else None,
        languages=FrozenList(shell.languages),
    )
    if found.problems:
        complain(found.problems)
        return None
    return found


def chosen(
    loaded: Parts,
    *,
    given: OrderedSequence[str],
) -> Iterator[Part] | None:
    paths = FrozenList(str(part.path) for part in loaded.entries)
    if unknown := FrozenList(path for path in given if path not in paths):
        complain(
            FrozenList(
                (
                    f"checks run: {path} is no part of {CHECKS_TOML}; fix: name"
                    f" one of {', '.join(paths)}"
                )
                for path in unknown
            ),
        )
        return None
    return (
        part for part in loaded.entries if not given or str(part.path) in given
    )


def declared_parts(
    shell: Shell,
    *,
    given: OrderedSequence[str],
) -> OrderedSequence[Part] | None:
    if not (found := read_parts(shell)):
        return None
    parts = chosen(found, given=given)
    return FrozenList(parts) if parts is not None else None


def pinned(verb: Verb, *, shell: Shell) -> Pins | None:
    match read_pins(shell.home):
        case Err(error):
            complain((f"checks {verb}: {error.message}",))
            return None
        case returned:
            return returned.value


UNRATCHETED: Final = (
    "checks verify: HEAD has no first parent here, as in a root commit or a"
    " shallow clone, so it skipped the check that no counted row's count"
    " rose; fix: fetch HEAD's parent, such as with `fetch-depth: 2`\n"
)


def ratchet(shell: Shell) -> int:
    match parent_exceptions_at(shell.folder):
        case Err(error):
            complain((error.message,))
            return 1
        case prior:
            before = prior.value
    if before is None:
        _ = shell.tell(UNRATCHETED)
        return 0
    match exceptions_at(shell.folder):
        case Err(error):
            complain((error.message,))
            return 1
        case current:
            after = current.value
    issues = FrozenList(
        ratcheted(
            before.entries,
            after=after.entries,
        )
    )
    complain(FrozenList(map(issue_line, issues)))
    return 1 if issues else 0


def ratcheted_checks(
    shell: Shell,
    *,
    mode: CommandMode,
    parts: OrderedSequence[Part],
) -> int:
    status = all_checked(shell, mode=mode, parts=parts)
    return max(status, verified_ratchets(shell)) if mode == "verify" else status


def verified_ratchets(shell: Shell) -> int:
    problems = baselines.problems(shell)
    complain(problems)
    return max(ratchet(shell), 1 if problems else 0)


def every(
    shell: Shell,
    *,
    mode: CommandMode,
    given: OrderedSequence[str],
) -> int:
    parts = declared_parts(shell, given=given)
    return (
        ratcheted_checks(shell, mode=mode, parts=parts)
        if parts is not None
        else 2
    )


def part_checked(
    shell: Shell,
    *,
    mode: Mode,
    stage: Stage,
    pins: Pins,
    part: Part,
) -> int:
    selection = Selection(
        mode=mode,
        checks=part.checks or None,
        stage=stage,
    )
    return checked(part, selection=selection, shell=shell, pins=pins)


def tasks_of(
    mode: Mode,
    *,
    stage: Stage,
    pins: Pins,
    parts: Iterable[Part],
) -> Iterator[tuple[str, Task]]:
    return (
        (
            str(part.path),
            partial(
                part_checked,
                mode=mode,
                stage=stage,
                pins=pins,
                part=part,
            ),
        )
        for part in parts
    )


def stage_checked(
    mode: Mode,
    *,
    stage: Stage,
    parts: OrderedSequence[Part],
    shell: Shell,
    pins: Pins,
) -> OrderedMapping[str, int]:
    others = FrozenList(part for part in parts if part.path.parts)
    roots = FrozenList(part for part in parts if not part.path.parts)
    statuses = FrozenOrderedDict(
        done
        for group in (others, roots)
        for done in concurrently(
            FrozenList(tasks_of(mode, stage=stage, pins=pins, parts=group)),
            shell=shell,
        ).items()
    )
    return FrozenOrderedDict(
        (path, statuses.get(path, UNFINISHED))
        for path in (str(part.path) for part in parts)
    )


def staged(
    mode: Mode,
    *,
    parts: OrderedSequence[Part],
    shell: Shell,
    pins: Pins,
) -> OrderedMapping[str, int]:
    return stages_checked(
        mode,
        stages=stages_of(mode, scope=shell.run_scope),
        parts=parts,
        shell=shell,
        pins=pins,
    )


def stages_checked(
    mode: Mode,
    *,
    stages: OrderedSequence[Stage],
    parts: OrderedSequence[Part],
    shell: Shell,
    pins: Pins,
) -> OrderedMapping[str, int]:
    if not stages:
        return FrozenOrderedDict()
    stage, *later = stages
    statuses = stage_checked(
        mode, stage=stage, parts=parts, shell=shell, pins=pins
    )
    if any(statuses.values()) or not later:
        return statuses
    return stages_checked(
        mode, stages=FrozenList(later), parts=parts, shell=shell, pins=pins
    )


def concluded(
    mode: Mode,
    *,
    parts: OrderedSequence[Part],
    shell: Shell,
    pins: Pins,
    unfetched: Failure | None,
) -> int:
    placed = replace(shell, unfetched=unfetched)
    warmed(
        shell.folder,
        prepare=Warmup.REACHABILITY
        if mode == "verify"
        and sum(1 for part in parts if part.path.parts) > ALONE
        else Warmup.INDEX,
    )
    statuses = staged(mode, parts=parts, shell=placed, pins=pins)
    complain(failures(mode, statuses=statuses))
    return max(statuses.values(), default=0)


def all_checked(
    shell: Shell,
    *,
    mode: CommandMode,
    parts: OrderedSequence[Part],
) -> int:
    pins = pinned(mode, shell=shell)
    if pins is None:
        return 2
    prepared = replace(shell, environment=shell.environment | selected(pins))
    scoped, share = scoped_run(prepared, mode=mode)
    match publication_at(scoped, mode=mode):
        case Err(error):
            _ = shell.tell(f"checks {mode}: {error}\n")
            return 2
        case returned:
            publication = returned.value
    placed = (
        staged_at(scoped, publication=publication)
        if publication is not None
        else scoped
    )
    run_checks = partial(concluded, mode, parts=parts, shell=placed, pins=pins)
    launch: Conclude = (
        partial(
            publishing,
            publication,
            shell=placed,
            launch=run_checks,
            plan_at=partial(plan_for, placed, run_notes=RunNotes.FETCHED),
        )
        if publication is not None and share
        else run_checks
    )
    remote = Remote(
        folder=shell.folder,
        mode=mode,
        environment=placed.environment,
        tools=shell.tools,
        tell=shell.tell,
    )
    return synced(
        remote,
        launch=launch,
        share=Sharing.ALLOWED if share else Sharing.LOCAL_ONLY,
    )


@do
def part_inputs(
    part: Part,
    *,
    shell: Shell,
    pins: Pins,
) -> Steps[Input | None, str]:
    if not (part.test_env or part.test_file_variables or part.test_trees):
        return None
    package = package_at(part, shell=shell)
    if package is None:
        unavailable = yield from Err[str, Input | None](part.language)
        return unavailable
    run = started_run(
        package,
        part=part,
        selection=Selection(mode="verify"),
        shell=shell,
        pins=pins,
    )
    digest = yield from test_inputs_of(run)
    return (
        Input("test inputs", part.path.as_posix(), digest)
        if digest is not None
        else None
    )


def proof_for(
    shell: Shell,
    *,
    number: int,
    parts: OrderedSequence[Part],
    mode: ProofMode,
) -> Proof | None:
    match read_pins(shell.home):
        case Err():
            return None
        case returned:
            installed = returned.value
    placed = replace(shell, environment=shell.environment | selected(installed))
    match collected(
        part_inputs(part, shell=placed, pins=installed) for part in parts
    ):
        case Err():
            return None
        case returned:
            findings = returned.value
    inputs = FrozenList(item for item in findings if item is not None)
    return queue_proof.proof_at(placed, number=number, inputs=inputs, mode=mode)


def publish_verified(
    shell: Shell,
    *,
    number: int,
    parts: OrderedSequence[Part],
) -> int:
    readonly = queue_proof.read_only(shell, number=number)
    before = proof_for(
        readonly, number=number, parts=parts, mode=ProofMode.PUBLISH
    )
    match ratcheted_checks(readonly, mode="verify", parts=parts):
        case 0:
            return publish_complete(
                readonly, before=before, number=number, parts=parts
            )
        case status:
            return status


def publish_complete(
    shell: Shell,
    *,
    before: Proof | None,
    number: int,
    parts: OrderedSequence[Part],
) -> int:
    after = proof_for(shell, number=number, parts=parts, mode=ProofMode.PUBLISH)
    if (
        before is not None
        and after is not None
        and before.message == after.message
        and queue_proof.exact_sources(before, shell=shell)
    ):
        match queue_proof.published(before):
            case Ok(value=True):
                _ = shell.tell(
                    "checks verify: published complete pass for the queue\n"
                )
                return 0
            case _:
                pass
    _ = shell.tell("checks verify: could not publish a complete queue pass\n")
    return 2


def verify(shell: Shell, *, proof_mode: ProofMode | None) -> int:
    parts = declared_parts(shell, given=FrozenList())
    if parts is None:
        return 2
    match proof_mode:
        case ProofMode.PUBLISH:
            number = queue_proof.pr_number(shell, mode=proof_mode)
            if number is None:
                _ = shell.tell(
                    "checks verify: proof publication needs LIBRARIAN_OUTCOME_SCOPE=pr/<number>\n"
                )
                return 2
            return publish_verified(shell, number=number, parts=parts)
        case ProofMode.REUSE:
            return verify_with_proof(shell, parts=parts)
        case _:
            return ratcheted_checks(shell, mode="verify", parts=parts)


def verify_with_proof(shell: Shell, *, parts: OrderedSequence[Part]) -> int:
    mode = (
        ProofMode.QUEUE
        if shell.environment.get("GITHUB_EVENT_NAME") == "merge_group"
        else ProofMode.REUSE
    )
    match queue_reused(shell, parts=parts, mode=mode):
        case Err():
            _ = shell.tell("checks verify: could not read the queue proof\n")
            return 2
        case Ok(value=True):
            status = verified_ratchets(shell)
            if mode is ProofMode.QUEUE:
                return queue_evidence.concluded(
                    shell, status=status, projects=()
                )
            return status
        case _ if mode is ProofMode.QUEUE:
            return queue_evidence.concluded(
                shell,
                status=queue_verified(shell, parts=parts),
                projects=(
                    (shell.folder / part.path).resolve() for part in parts
                ),
            )
        case _:
            return ratcheted_checks(shell, mode="verify", parts=parts)


@catching(GitError, KeyError, OSError, ValueError)
def queue_reused(
    shell: Shell,
    *,
    parts: OrderedSequence[Part],
    mode: ProofMode,
) -> bool:
    number = queue_proof.pr_number(shell, mode=mode)
    if number is None:
        return False
    started = shell.clock()
    proof = proof_for(shell, number=number, parts=parts, mode=mode)
    if proof is None:
        return False
    match queue_proof.reused(proof):
        case Ok(value=True):
            elapsed = shell.clock() - started
            _ = shell.write(
                f"checks verify: reused complete pass without per-unit planning ({elapsed:.2f}s)\n"
            )
            return True
        case Err(error) if mode is ProofMode.QUEUE:
            raise error
        case _:
            return False


QUEUE_TOKENS: Final = FrozenOrderedSet(("GH_TOKEN", "GITHUB_TOKEN"))


@contextmanager
def without_queue_tokens() -> Generator[None]:
    tokens = FrozenOrderedDict(
        (name, token)
        for name in QUEUE_TOKENS
        if (token := os.environ.pop(name, None)) is not None
    )
    try:
        yield
    finally:
        os.environ.update(tokens.items())


def queue_verified(shell: Shell, *, parts: OrderedSequence[Part]) -> int:
    pins = pinned("verify", shell=shell)
    if pins is None:
        return 2
    environment = FrozenOrderedDict(
        (name, value)
        for name, value in shell.environment.items()
        if name not in QUEUE_TOKENS
    )
    placed = replace(shell, environment=environment | selected(pins))
    remote = Remote(
        folder=shell.folder,
        mode="verify",
        environment=shell.environment,
        tools=shell.tools,
        tell=shell.tell,
    )
    with without_queue_tokens():
        status = synced(
            remote,
            launch=partial(
                queue_concluded, shell=placed, pins=pins, parts=parts
            ),
        )
    return max(status, verified_ratchets(placed))


def queue_concluded(
    *,
    shell: Shell,
    pins: Pins,
    parts: OrderedSequence[Part],
    unfetched: Failure | None,
) -> int:
    if unfetched is not None:
        return 2
    warmed(
        shell.folder,
        prepare=Warmup.REACHABILITY
        if sum(1 for part in parts if part.path.parts) > ALONE
        else Warmup.INDEX,
    )
    statuses = stage_checked(
        "queue", stage="all", parts=parts, shell=shell, pins=pins
    )
    status = max(statuses.values(), default=0)
    if status:
        _ = shell.tell("checks verify: merge queue checks failed\n")
    return status


def skills_context(shell: Shell, *, pins: Pins) -> Context:
    return Context(
        project=shell.folder,
        standards=shell.home,
        pins=pins,
        snapshot=worktree(shell.folder),
        logs=logs_in(shell.root, name="skills"),
        tools=shell.tools,
        environment=shell.environment,
        languages=FrozenOrderedDict(files_of(shell.languages)),
    )


def skills_written(shell: Shell) -> int:
    if read_parts(shell) is None:
        return 2
    pins = pinned("skills", shell=shell)
    return skills_pinned(shell, pins=pins) if pins is not None else 2


def skills_pinned(shell: Shell, *, pins: Pins) -> int:
    match exceptions_at(shell.folder):
        case Err(error):
            complain((f"checks skills: {error.message}",))
            return 2
        case found_exceptions:
            exceptions = found_exceptions.value
    found = skills.taught(
        shell.folder,
        standards=shell.home.as_posix(),
        loaders=shell.languages,
        exceptions=exceptions,
        paths=FrozenList(
            entry.path for entry in project_entries(worktree(shell.folder))
        ),
    )
    match skills.wanted(found, context=skills_context(shell, pins=pins)):
        case Err(error):
            complain((f"checks skills: {error.message}",))
            return 2
        case returned:
            desired = returned.value
    changed = skills.written(shell.folder, wanted=desired)
    for path in changed:
        _ = shell.write(f"checks skills: wrote {path}\n")
    complain(skills.unguided_lines(found, folder=shell.folder))
    return 0


def keys_for(
    part: Part,
    *,
    shell: Shell,
    pins: Pins,
    host: Host,
) -> Result[runner.PlanKeys, FrozenList[str]]:
    found = package_at(part, shell=shell)
    if found is None:
        return Err(FrozenList())
    selection = Selection(mode="verify", checks=part.checks or None)
    started = started_run(
        found, part=part, selection=selection, shell=shell, pins=pins
    )
    match plan_keys(started, host=host):
        case Err(error=errors):
            return Err(FrozenList(f"{part.path}: {error}" for error in errors))
        case keys:
            return keys


def attested(shell: Shell, *, plan: OutcomePlan) -> OutcomePlan | None:
    if not clean_commit(shell, commit=plan.commit):
        complain(("checks outcome-plan: checkout changed during planning",))
        return None
    match repository(shell.folder):
        case Err(error):
            complain((f"checks outcome-plan: {error.message}",))
            return None
        case returned:
            opened = returned.value
    match catching(OSError, ValueError)(attest_plan)(opened, plan):
        case Err(error):
            complain((f"checks outcome-plan: {error}",))
            return None
        case _:
            pass
    return plan


def loaded_runs(shell: Shell) -> bool:
    match repository(shell.folder):
        case Err(error):
            complain((f"checks outcome-plan: {error.message}",))
            return False
        case returned:
            opened = returned.value
    failed = notes.runs_fetched(opened, environment=shell.environment)
    if failed is not None:
        complain((
            f"checks outcome-plan: could not load run notes: {failed.diagnostic}",
        ))
    return failed is None


def planning_inputs(shell: Shell) -> tuple[OrderedSequence[Part], Pins] | None:
    parts = declared_parts(shell, given=FrozenList())
    if parts is None:
        return None
    pins = pinned("outcome-plan", shell=shell)
    return (parts, pins) if pins is not None else None


class RunNotes(Enum):
    FETCH = auto()
    FETCHED = auto()


def plan_for(
    shell: Shell,
    *,
    commit: str,
    run_notes: RunNotes = RunNotes.FETCH,
    verification: Path | None = None,
) -> OutcomePlan | None:
    if not clean_commit(shell, commit=commit):
        complain((
            (
                "checks outcome-plan: use a complete clean checkout at the"
                " repository root with HEAD at the named commit"
            ),
        ))
        return None
    if run_notes is RunNotes.FETCH and not loaded_runs(shell):
        return None
    inputs = planning_inputs(shell)
    if inputs is None:
        return None
    parts, pins = inputs
    placed = replace(shell, environment=shell.environment | selected(pins))
    planning = Host(
        interpreter=None, clock=shell.clock, write=shell.write, tell=shell.tell
    )
    warmed(
        shell.folder,
        prepare=(
            Warmup.REACHABILITY
            if sum(1 for part in parts if part.path.parts) > ALONE
            else Warmup.INDEX
        ),
    )
    match collected(
        keys_for(part, shell=placed, pins=pins, host=planning) for part in parts
    ):
        case Err(error):
            complain(error)
            return None
        case returned:
            planned = returned.value
    checked = FrozenOrderedSet(
        key for batch in planned for key in batch.verification
    )
    keys = checked | FrozenOrderedSet(
        key for batch in planned for key in batch.mutations
    )
    plan = OutcomePlan(commit=commit, keys=FrozenList(sorted(keys)))
    trusted = attested(shell, plan=plan)
    if trusted is not None and verification is not None:
        queue_evidence.write_keys(verification, commit=commit, keys=checked)
    return trusted


def outcome_plan(
    shell: Shell,
    *,
    commit: str,
    verification: Path | None,
) -> int:
    found = plan_for(shell, commit=commit, verification=verification)
    if found is None:
        return 2
    _ = shell.write(plan_json(found))
    return 0


def explored(
    shell: Shell,
    *,
    part_name: str,
    targets: OrderedSequence[str],
    seconds: int,
) -> int:
    if seconds <= 0:
        _ = shell.tell("checks explore: --seconds must be a positive integer\n")
        return 2
    if any(target.startswith("-") for target in targets):
        _ = shell.tell(
            "checks explore: supply test selectors without options\n"
        )
        return 2
    match declared_parts(shell, given=FrozenList((part_name,))):
        case [part]:
            pass
        case _:
            return 2
    match package_at(part, shell=shell):
        case Package(explore=runner) if runner is not None:
            pass
        case _:
            _ = shell.tell(
                f"checks explore: no property runner for {part_name}\n"
            )
            return 2
    pins = pinned("explore", shell=shell)
    if pins is None:
        return 2
    project = shell.folder / part.path
    context = Context(
        project=project,
        standards=shell.home,
        pins=pins,
        snapshot=worktree(project),
        logs=logs_in(shell.root, name="explore"),
        tools=shell.tools,
        environment=shell.environment | selected(pins),
    )
    return exploration.run(
        context,
        command=partial(runner, context, targets=targets),
        seconds=seconds,
        write=shell.write,
    )


def proof_options(verification: ArgumentParser) -> None:
    proofs = verification.add_mutually_exclusive_group()
    _ = proofs.add_argument(
        "--publish-proof",
        action="store_const",
        const=ProofMode.PUBLISH,
        dest="proof_mode",
        help="publish a complete ordinary verification for the open pull request",
    )
    _ = proofs.add_argument(
        "--reuse-proof",
        action="store_const",
        const=ProofMode.REUSE,
        dest="proof_mode",
        help="reuse a complete pass for an identical merge-group tree",
    )


def exploration_options(exploring: ArgumentParser) -> None:
    _ = exploring.add_argument(
        "--seconds",
        type=int,
        default=exploration.BUDGET,
        help="wall-clock budget in seconds (default: %(default)s)",
    )
    _ = exploring.add_argument("part", metavar="PART")
    _ = exploring.add_argument(
        "targets",
        nargs="+",
        metavar="TEST",
        help="pytest node IDs, Cargo test name filters, or Vitest file filters",
    )


def parser() -> ArgumentParser:
    found = ArgumentParser(
        prog="checks",
        description=f"Run, verify or fix the checks of the parts in {CHECKS_TOML}.",
        allow_abbrev=False,
    )
    commands = found.add_subparsers(dest="command", required=True)
    running = commands.add_parser(
        "run",
        help="run checks without a pass, record the passes and push them",
        allow_abbrev=False,
    )
    _ = running.add_argument(
        "--static",
        action="store_const",
        const="static",
        dest="run_scope",
        help="run the fast checks only, skipping tests and project commands",
    )
    _ = running.add_argument(
        "parts",
        nargs="*",
        metavar="PART",
        help="the parts to run, all if none",
    )
    verification = commands.add_parser(
        "verify",
        help="run nothing; fail naming each check without a pass",
    )
    proof_options(verification)
    planning = commands.add_parser(
        "outcome-plan",
        help="emit the complete verification keys at a clean checkout's commit",
    )
    _ = planning.add_argument("commit", help="the full object ID of HEAD")
    _ = planning.add_argument(
        "--verification-keys",
        type=Path,
        metavar="FILE",
        help="also write the keys checked by verify without aggregate mutation keys",
    )
    mutating = commands.add_parser(
        "mutate",
        help="measure mutation survivors",
    )
    _ = mutating.add_argument(
        "parts",
        nargs="*",
        metavar="PART",
        help="the parts to measure, all if none",
    )
    generating = commands.add_parser(
        "generate",
        help="refresh generated sections in project documentation",
        allow_abbrev=False,
    )
    _ = generating.add_argument("name", choices=("architecture",))
    exploring = commands.add_parser(
        "explore",
        help="draw fresh property examples for selected core tests",
    )
    exploration_options(exploring)
    fixing = commands.add_parser(
        "fix",
        help="write the fixes the checks declare and name each file changed",
    )
    _ = fixing.add_argument(
        "parts",
        nargs="*",
        metavar="PART",
        help="the parts to fix, all if none",
    )
    _ = commands.add_parser(
        "skills",
        help=(
            "write the agent skills the enabled rules teach into"
            " .agents/skills and name each rule without a note or topic"
        ),
    )
    return found


@final
class Commanded:
    command: Verb = "verify"
    name: str = ""
    run_scope: RunScope = "full"
    parts: Iterable[str] | None = None
    commit: str = ""
    verification_keys: Path | None = None
    proof_mode: ProofMode | None = None
    part: str = ""
    targets: Iterable[str] = ()
    seconds: int = exploration.BUDGET


def owning(shell: Shell, *, work: Callable[[Shell], int]) -> int:
    with owned(base_of(shell.environment)) as root:
        temp = FrozenOrderedDict.of({TMPDIR: str(root.temp)})
        return work(
            replace(shell, root=root, environment=shell.environment | temp),
        )


def generated(shell: Shell, *, name: str) -> int:
    match generate(shell.folder, name=name):
        case Err(error):
            _ = shell.tell(f"checks generate: {error.message}\n")
            return 1
        case changed:
            for path in changed.value:
                _ = shell.write(f"checks generate: wrote {path}\n")
            return 0


def commanded(shell: Shell, *, given: Iterable[str]) -> int:
    command = parser().parse_args(FrozenList(given), namespace=Commanded())
    parts = FrozenList(command.parts or ())
    match command.command:
        case "verify":
            return owning(
                shell,
                work=partial(verify, proof_mode=command.proof_mode),
            )
        case "fix":
            return owning(shell, work=partial(fixed, given=parts))
        case "generate" | "skills":
            return (
                skills_written(shell)
                if command.command == "skills"
                else generated(shell, name=command.name)
            )
        case "outcome-plan":
            return owning(
                shell,
                work=partial(
                    outcome_plan,
                    commit=command.commit,
                    verification=command.verification_keys,
                ),
            )
        case "explore":
            return owning(
                shell,
                work=partial(
                    explored,
                    part_name=command.part,
                    targets=FrozenList(command.targets),
                    seconds=command.seconds,
                ),
            )
        case mode:
            return owning(
                replace(shell, run_scope=command.run_scope),
                work=partial(every, mode=mode, given=parts),
            )


def main() -> int:
    _, *given = sys.argv
    shell = Shell(
        folder=Path.cwd(),
        environment=FrozenOrderedDict.of(os.environ),
        tools=SUBPROCESSES,
        home=standards(),
        languages=FrozenOrderedDict.of(languages()),
        clock=monotonic,
        write=told,
        tell=sys.stderr.write,
    )
    return commanded(shell, given=given)
