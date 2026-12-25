from functools import partial
from typing import final
lazy from pathlib import PurePosixPath

import std.effect
from librarian.core.process_inputs import CallOutcome, Evaluated
from librarian.shell.process_inputs import prior_evaluations
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.exceptions import RULES
from checks.languages.syntax_report import Answer, decoded
from checks.plan.verdicts import FAILED
from checks.runtime.process import kept
from checks.runtime.runner import log_of
lazy from checks.base.values import Verdict
lazy from checks.languages.syntax_inputs import Batch, Plan, Selection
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
    selection: Selection,
    module: wasm.Module,
) -> Result[Answer, Malformed]:
    prefix = len(selection.policy).to_bytes(4, "big")
    frame = prefix + selection.policy + request.argument
    match module.evaluate("scan", argument=frame):
        case Ok(data):
            return decoded(
                data, path=path, request=request, rules=selection.rules
            )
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
    selection: Selection,
    module: wasm.Module,
) -> std.effect.Steps[tuple[PurePosixPath, Answer], Verdict]:
    run = partial(
        evaluated, path, request=request, selection=selection, module=module
    )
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
    pending: OrderedMapping[PurePosixPath, FrozenOrderedSet[str]],
) -> std.effect.Steps[FrozenOrderedDict[PurePosixPath, Answer], Verdict]:
    groups = FrozenOrderedSet(rules for rules in pending.values() if rules)
    if not groups:
        return FrozenOrderedDict()
    selections = FrozenOrderedDict(
        (group, batch.select(group)) for group in groups
    )
    if None in selections.values():
        yield from Err(FAILED)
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
                context,
                path=path,
                request=request,
                selection=selection,
                module=module,
            )
            for path, request in batch.requests.items()
            if (rules := pending.get(path))
            and (selection := selections.get(rules)) is not None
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
    previous: OrderedSequence[Evaluated],
) -> std.effect.Steps[ResultReport, Verdict]:
    pending = batch.calls.remaining(previous)
    reused = FrozenOrderedSet(
        path for path, rules in pending.items() if not rules
    )
    answers = yield from scanned(
        context, plan=plan, batch=batch, pending=pending
    )
    outcomes = FrozenOrderedDict(
        (path, answer.outcome if answer is not None else CallOutcome.CLEAN)
        for path in batch.requests
        if (answer := answers.get(path)) is not None or path in reused
    )
    evidence = Evaluated(calls=batch.calls, outcomes=outcomes)
    if not evidence.covered():
        yield from Err(FAILED)
    text = "".join(answer.text for answer in answers.values())
    executions = sum(len(rules) for rules in pending.values())
    total = len(batch.calls.operations) * len(pending)
    summary = f"syntax {name} program={batch.calls.program()} fresh={len(answers)} reused={len(reused)} evaluated_rules={executions} retained_rules={total - executions}\n"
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
    lookup = partial(prior_evaluations, context.project, check=context.local)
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
