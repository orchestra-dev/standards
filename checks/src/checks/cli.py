import os
import sys
from contextlib import contextmanager
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Final, Literal, assert_never
lazy from collections.abc import Callable, Generator, Iterable, Iterator

from librarian.core.receipts import coverage
from librarian.core.resync import IndexPolicy
from librarian.shell.execution import Output, Task
from librarian.shell.interfaces.library import CommandGraph
from librarian.shell.outcome_plan import (
    OutcomePlan,
    attest_plan,
    plan_json,
)
from pygit2 import GitError
from std import runtime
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
from checks.plan.declaration import CommandMode, Context, Mode
from checks.plan.host import Shell
from checks.plan.package import Loader, Package, Run
from checks.plan.parts import failures
from checks.plan.selection import Selection, Stage, stages_of
from checks.plan.tools import probed, unused_pins
from checks.runtime import (
    baselines,
    briefs,
    exploration,
    measurements,
    notes,
    options,
    queue_evidence,
    queue_proof,
    receipts,
    runner,
    standards_source,
)
from checks.runtime.cache import workers
from checks.runtime.fixing import fixes
from checks.runtime.git import repository, worktree
from checks.runtime.installed_tools import (
    RUNTIME,
    interpreter,
    packaged_pins,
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
from checks.runtime.package import languages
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
from checks.runtime.temp import TMPDIR, base_of, logs_in, owned
from checks.runtime.units import Warmup, warmed
lazy from checks.base.pins import Pins
lazy from checks.base.sides import Files
lazy from checks.plan.declaration import AdapterSource
lazy from checks.plan.host import NoteFailure
lazy from checks.plan.parts import Part, Parts
lazy from checks.runtime.fixing import Fixed
lazy from checks.runtime.queue_proof import Proof
lazy from checks.runtime.runner import Conclude, Prepared
lazy from checks.runtime.standards_source import CommandSources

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


def host(
    shell: Shell,
    *,
    pins: Pins,
    sources: CommandSources | None = None,
) -> Host:
    return Host(
        interpreter=interpreter(shell, pins=pins),
        profile=shell.profile,
        accepted=shell.accepted,
        journal=shell.root,
        graph=shell.graph,
        sources=sources,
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
        directories=shell.graph.directories
        if shell.graph is not None
        else None,
    )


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
    sources: CommandSources | None = None,
) -> int:
    found = package_at(part, shell=shell)
    if found is None:
        return 2
    started = started_run(
        found,
        part=part,
        selection=selection,
        shell=shell,
        pins=pins,
    )
    ready = runner.prepared(
        started, host=host(shell, pins=pins, sources=sources)
    )
    if blocked(ready, part=part, shell=shell):
        return 2
    return run_prepared(ready, unfetched=shell.unfetched)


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
    complain(map(issue_line, issues))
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
    started = shell.clock()
    status = run_parts(shell, mode=mode, given=given)
    if status is None:
        return 2
    if mode != "verify":
        report_total(
            shell,
            mode=mode,
            started=started,
            status=status,
            scope="parts" if given else shell.run_scope,
        )
    return status


def run_parts(
    shell: Shell,
    *,
    mode: CommandMode,
    given: OrderedSequence[str],
) -> int | None:
    ledger = receipts.runs(shell) if mode == "run" else None
    before = ledger.start() if ledger is not None else None
    placed = (
        replace(shell, root=replace(shell.root, run=before.run))
        if before is not None and shell.root is not None
        else shell
    )
    parts = declared_parts(placed, given=given)
    if parts is None:
        return None
    status = ratcheted_checks(placed, mode=mode, parts=parts)
    if status or before is None or given or placed.run_scope != "full":
        return status
    return receipts.finished(
        before,
        shell=placed,
        projects=((placed.folder / part.path).resolve() for part in parts),
        stages=stages_of(mode),
    )


def staged(
    mode: Mode,
    *,
    parts: OrderedSequence[Part],
    shell: Shell,
    pins: Pins,
    sources: CommandSources | None = None,
) -> OrderedMapping[str, int]:
    def part_checked(stage: Stage, output: Output, *, part: Part) -> int:
        selection = Selection(
            mode=mode, checks=part.checks or None, stage=stage
        )
        placed = replace(shell, write=output.write, tell=output.tell)
        return checked(
            part, selection=selection, shell=placed, pins=pins, sources=sources
        )

    tasks = FrozenOrderedDict[str, Task[Stage]](
        (str(part.path), partial(part_checked, part=part)) for part in parts
    )
    return workers(shell.environment).run(
        tasks,
        stages=stages_of(mode, scope=shell.run_scope),
        output=Output(write=shell.write, tell=shell.tell),
        last=FrozenOrderedSet(
            str(part.path) for part in parts if not part.path.parts
        ),
    )


def report_total(
    shell: Shell,
    *,
    mode: Mode,
    started: float,
    status: int,
    scope: str,
) -> None:
    elapsed = shell.clock() - started
    _ = shell.tell(f"checks {mode}: {elapsed:.2f}s elapsed\n")
    measurements.elapsed(
        shell, mode=mode, scope=scope, seconds=elapsed, status=status
    )


def adapter_sources(
    shell: Shell,
    *,
    parts: OrderedSequence[Part],
) -> Iterator[AdapterSource]:
    for part in parts:
        match package_at(part, shell=shell):
            case Package(source=source) if source is not None:
                yield source
            case _:
                continue
        project = shell.folder / part.path
        enabled = skills.enabled(project, loaders=shell.languages)
        yield from (
            each.package.source
            for each in enabled.values()
            if each.package.source is not None
        )


def command_inputs(
    shell: Shell,
    *,
    mode: Mode,
    parts: OrderedSequence[Part],
) -> Result[CommandSources | None, str]:
    if mode not in {"run", "verify"} or not runner.local_environment(
        shell.environment, profile=shell.profile
    ):
        return Ok(None)
    if (
        shell.home != packaged_pins()
        and runner.outside_commit(root=shell.folder, home=shell.home) is None
    ):
        return Ok(None)
    adapters = FrozenOrderedSet(adapter_sources(shell, parts=parts))
    if not adapters:
        return Ok(None)
    match standards_source.command_sources(shell.home, adapters=adapters):
        case Err(error):
            return Err(
                f"could not identify the local Standards inputs: {error}"
            )
        case found:
            return Ok(found.value)


def concluded(
    mode: Mode,
    *,
    parts: OrderedSequence[Part],
    shell: Shell,
    pins: Pins,
    unfetched: NoteFailure | None,
) -> int:
    placed = replace(shell, unfetched=unfetched)
    if sum(1 for part in parts if part.path.parts) > 1:
        warmed(
            shell.folder,
            graph=shell.graph,
            prepare=Warmup.REACHABILITY if mode == "verify" else Warmup.INDEX,
        )
    match command_inputs(placed, mode=mode, parts=parts):
        case Err(error):
            _ = shell.tell(f"checks {mode}: {error}\n")
            return 2
        case captured:
            sources = captured.value
    statuses = staged(
        mode, parts=parts, shell=placed, pins=pins, sources=sources
    )
    complain(failures(mode, statuses=statuses))
    result = max(statuses.values(), default=0)
    if result or sources is None:
        return result
    if command_inputs(placed, mode=mode, parts=parts) != captured:
        _ = shell.tell(
            f"checks {mode}: Standards inputs changed during the command\n"
        )
        return 2
    return 0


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
            return pinned_proof(
                shell,
                number=number,
                parts=parts,
                mode=mode,
                installed=returned.value,
            )


def pinned_proof(
    shell: Shell,
    *,
    number: int,
    parts: OrderedSequence[Part],
    mode: ProofMode,
    installed: Pins,
) -> Proof | None:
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
            return verified_locally(shell, parts=parts)


def verified_locally(shell: Shell, *, parts: OrderedSequence[Part]) -> int:
    proof = receipts.accepted(shell)
    if proof is None or not proof.coverage.executions:
        return ratcheted_checks(shell, mode="verify", parts=parts)
    _ = shell.tell(
        f"checks verify: confirming fresh results from {proof.run} for tree {proof.checkout.tree}\n"
    )
    placed = replace(
        shell, accepted=FrozenOrderedSet(proof.coverage.executions)
    )
    status = ratcheted_checks(placed, mode="verify", parts=parts)
    if not status and not receipts.matches(
        proof,
        shell=shell,
        projects=((shell.folder / part.path).resolve() for part in parts),
    ):
        _ = shell.tell(
            "checks verify: the receipt covers a different set of checks\n"
        )
        return 1
    if not status and receipts.accepted(shell) != proof:
        _ = shell.tell(
            "checks verify: execution receipt changed during verification\n"
        )
        return 2
    return status


def verify_with_proof(shell: Shell, *, parts: OrderedSequence[Part]) -> int:
    started = shell.clock()
    pins = pinned("verify", shell=shell)
    if pins is None:
        return 2
    mode = (
        ProofMode.QUEUE
        if shell.environment.get("GITHUB_EVENT_NAME") == "merge_group"
        else ProofMode.REUSE
    )
    status = proof_checked(shell, parts=parts, mode=mode, pins=pins)
    if mode is ProofMode.QUEUE:
        report_total(
            shell, mode="queue", started=started, status=status, scope="full"
        )
    return status


def proof_checked(
    shell: Shell,
    *,
    parts: OrderedSequence[Part],
    mode: ProofMode,
    pins: Pins,
) -> int:
    match queue_reused(shell, parts=parts, mode=mode, pins=pins):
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
                status=queue_verified(shell, parts=parts, pins=pins),
                projects=(
                    (shell.folder / part.path).resolve() for part in parts
                ),
            )
        case _:
            return verified_locally(shell, parts=parts)


@catching(GitError, KeyError, OSError, ValueError)
def queue_reused(
    shell: Shell,
    *,
    parts: OrderedSequence[Part],
    mode: ProofMode,
    pins: Pins,
) -> bool:
    number = queue_proof.pr_number(shell, mode=mode)
    if number is None:
        return False
    started = shell.clock()
    proof = pinned_proof(
        shell, number=number, parts=parts, mode=mode, installed=pins
    )
    if proof is None:
        return False
    match queue_proof.reused(proof):
        case Ok(value=True) if still_proven(shell, parts=parts):
            elapsed = shell.clock() - started
            _ = shell.write(
                f"checks verify: reused complete pass after checking eligibility ({elapsed:.2f}s)\n"
            )
            return True
        case Err(error) if mode is ProofMode.QUEUE:
            raise error
        case _:
            return False


def silent(_line: str) -> None:
    return None


def still_proven(shell: Shell, *, parts: OrderedSequence[Part]) -> bool:
    placed = replace(shell, write=silent, tell=silent)
    return all_checked(placed, mode="verify", parts=parts) == 0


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


def queue_verified(
    shell: Shell,
    *,
    parts: OrderedSequence[Part],
    pins: Pins,
) -> int:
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
    unfetched: NoteFailure | None,
) -> int:
    if unfetched is not None:
        return 2
    if sum(1 for part in parts if part.path.parts) > 1:
        warmed(shell.folder, graph=shell.graph, prepare=Warmup.REACHABILITY)
    statuses = staged("queue", parts=parts, shell=shell, pins=pins)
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
    work = skills.wanted(found, context=skills_context(shell, pins=pins))
    match work > runtime.run(core_limit=1):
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
        interpreter=None,
        graph=shell.graph,
        clock=shell.clock,
        write=shell.write,
        tell=shell.tell,
        profile=shell.profile,
    )
    match collected(
        keys_for(part, shell=placed, pins=pins, host=planning) for part in parts
    ):
        case Err(error):
            complain(error)
            return None
        case returned:
            planned = returned.value
    return attested_batches(
        shell, commit=commit, planned=planned, verification=verification
    )


def attested_batches(
    shell: Shell,
    *,
    commit: str,
    planned: OrderedSequence[runner.PlanKeys],
    verification: Path | None,
) -> OutcomePlan | None:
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
        receipts.write_expected(
            verification,
            audited=(key for batch in planned for key in batch.audited),
            coverage=coverage(batch.coverage for batch in planned),
        )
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
        command=runner(context, targets=targets),
        seconds=seconds,
        write=shell.write,
    )


def index_policy(shell: Shell) -> IndexPolicy:
    if runner.local_environment(shell.environment, profile=shell.profile):
        return IndexPolicy.LOCAL
    return IndexPolicy.BUILD_IF_NEEDED


def owning(
    shell: Shell,
    *,
    work: Callable[[Shell], int],
    policy: IndexPolicy = IndexPolicy.BUILD_IF_NEEDED,
) -> int:
    with owned(base_of(shell.environment)) as root:
        temp = FrozenOrderedDict.of({TMPDIR: str(root.temp)})
        placed = replace(
            shell,
            root=root,
            graph=CommandGraph(policy=policy, marker=root.temp),
            environment=shell.environment | temp,
        )
        return work(placed)


def generated(shell: Shell, *, name: str) -> int:
    match generate(shell.folder, name=name) > runtime.run(core_limit=1):
        case Err(error):
            _ = shell.tell(f"checks generate: {error.message}\n")
            return 1
        case changed:
            for path in changed.value:
                _ = shell.write(f"checks generate: wrote {path}\n")
            return 0


def written(
    shell: Shell,
    *,
    command: options.Skills | options.Generate | options.Brief,
) -> int:
    match command:
        case options.Skills():
            return skills_written(shell)
        case options.Generate(name=name):
            return generated(shell, name=name)
        case options.Brief():
            return briefs.written(shell, command=command)
        case _:
            assert_never(command)


def commanded(shell: Shell, *, given: Iterable[str]) -> int:
    match command := options.parser().parse(given):
        case options.Verify(proof_mode=mode):
            return owning(
                shell,
                work=partial(verify, proof_mode=mode),
                policy=IndexPolicy.BUILD_IF_NEEDED
                if mode is not None
                else index_policy(shell),
            )
        case options.Fix(parts=parts):
            return owning(shell, work=partial(fixed, given=parts))
        case options.Skills() | options.Generate() | options.Brief():
            return written(shell, command=command)
        case options.Plan():
            return owning(
                shell,
                work=partial(
                    outcome_plan,
                    commit=command.commit,
                    verification=command.verification_keys,
                ),
            )
        case options.Explore():
            return owning(
                shell,
                work=partial(
                    explored,
                    part_name=command.part,
                    targets=command.targets,
                    seconds=command.seconds,
                ),
            )
        case options.Run() | options.Mutate():
            scope = (
                command.run_scope
                if isinstance(command, options.Run)
                else "full"
            )
            return owning(
                replace(shell, run_scope=scope),
                work=partial(every, mode=command.command, given=command.parts),
                policy=index_policy(shell)
                if isinstance(command, options.Run)
                else IndexPolicy.BUILD_IF_NEEDED,
            )
        case _:
            assert_never(command)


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
