from functools import partial
from typing import final
lazy from pathlib import PurePosixPath

import std.effect
from librarian.core.process_inputs import CallOutcome, Evaluated
from librarian.shell.process_inputs import clean_calls
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from librarian.core.digests import Digest
lazy from std.collections import OrderedSet

from checks.base.exceptions import RULES
from checks.languages.syntax_report import Answer, decoded
from checks.plan.verdicts import FAILED
from checks.runtime.process import kept
from checks.runtime.runner import log_of
lazy from checks.base.values import Verdict
lazy from checks.languages.syntax_inputs import Batch, Plan
lazy from checks.languages.syntax_report import Request
lazy from checks.plan.declaration import Context
lazy from checks.runtime import wasm


@final
@stateful
class ResultReport:
    text: str
    evidence: Evaluated


def evaluated(
    path: PurePosixPath,
    *,
    request: Request,
    batch: Batch,
    module: wasm.Module,
) -> Result[Answer, Malformed]:
    prefix = len(batch.policy).to_bytes(4, "big")
    frame = prefix + batch.policy + request.argument
    match module.evaluate("scan", argument=frame):
        case Ok(data):
            return decoded(data, path=path, request=request, rules=batch.rules)
        case failed:
            return Err(
                Malformed(message=f"syntax execution failed: {failed.error}")
            )


@std.effect.do
def run_file(
    context: Context,
    *,
    path: PurePosixPath,
    request: Request,
    batch: Batch,
    module: wasm.Module,
) -> std.effect.Steps[tuple[PurePosixPath, Answer], Verdict]:
    run = partial(evaluated, path, request=request, batch=batch, module=module)
    match (yield from blocking.call(run).merged()):
        case Answer() as answer:
            return path, answer
        case failure:
            log = log_of(context, name=RULES)
            yield from kept(log, text=f"{path}: {failure.message}\n".encode())
            failed = yield from Err(FAILED)
            return failed


@std.effect.do
def scanned(
    context: Context,
    *,
    plan: Plan,
    batch: Batch,
    reused: OrderedSet[PurePosixPath],
) -> std.effect.Steps[FrozenOrderedDict[PurePosixPath, Answer], Verdict]:
    if len(reused) == len(batch.requests):
        return FrozenOrderedDict()
    compile_module = partial(
        wasm.compiled, plan.runtime.program, _runtime=plan.runtime.identity
    )
    match (yield from blocking.call(compile_module).merged()):
        case wasm.Module() as module:
            pass
        case error:
            log = log_of(context, name=RULES)
            yield from kept(
                log, text=f"syntax compilation failed: {error}\n".encode()
            )
            failed = yield from Err(FAILED)
            return failed
    fresh = yield from std.effect.collected(
        (
            run_file(
                context, path=path, request=request, batch=batch, module=module
            )
            for path, request in batch.requests.items()
            if path not in reused
        ),
        at_once=context.jobs,
    )
    return FrozenOrderedDict(fresh)


@std.effect.do
def execute(
    context: Context,
    *,
    name: str,
    plan: Plan,
    batch: Batch,
    previous: OrderedSet[Digest],
) -> std.effect.Steps[ResultReport, Verdict]:
    reused = batch.calls.reusable(previous)
    answers = yield from scanned(context, plan=plan, batch=batch, reused=reused)
    outcomes = FrozenOrderedDict(
        (path, answer.outcome if answer is not None else CallOutcome.CLEAN)
        for path in batch.requests
        if (answer := answers.get(path)) is not None or path in reused
    )
    evidence = Evaluated(calls=batch.calls, outcomes=outcomes)
    if not evidence.covered():
        yield from Err(FAILED)
    text = "".join(answer.text for answer in answers.values())
    summary = f"syntax {name} program={batch.calls.program} fresh={len(answers)} reused={len(reused)}\n"
    decisions = "".join(
        f"syntax {name} {'reuse' if path in reused else 'scan'} {outcome.value} {path}\n"
        for path, outcome in outcomes.items()
    )
    log = log_of(context, name=RULES)
    yield from kept(log, text=(summary + decisions).encode())
    output = context.logs / f"ast-grep-{name}.jsonl"
    yield from kept(output, text=text.encode(), mode="truncate")
    return ResultReport(text=text, evidence=evidence)


@std.effect.do
def reports(
    context: Context,
    *,
    plan: Plan,
) -> std.effect.Steps[FrozenList[ResultReport], Verdict]:
    if context.local is None:
        failed = yield from Err(FAILED)
        return failed
    lookup = partial(clean_calls, context.project, check=context.local)
    previous = yield from blocking.call(lookup)
    found = yield from std.effect.collected(
        (
            execute(
                context, name=name, plan=plan, batch=batch, previous=previous
            )
            for name, batch in plan.batches.items()
        ),
        at_once=1,
    )
    return found
