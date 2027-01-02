from functools import partial
from pathlib import Path, PurePosixPath
from typing import Protocol, final
lazy from collections.abc import Callable, Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.effect import Effect
from std.record import stateful
from std.result import Result, Steps, do
from std.schema import Malformed
from std.stream import step

from checks.base.exceptions import ExceptedSources
from checks.base.git_index import listed
from checks.base.values import Outcome, Verdict
from checks.languages.judging import exceptions_at, readable_texts, ruled
from checks.rules.repository import policy
from checks.runtime.schemas import DECODERS, staged
lazy from checks.base.comments import Source
lazy from checks.base.exceptions import Issue
lazy from checks.base.schema import Records, Wanted
lazy from checks.plan.declaration import Context
lazy from checks.rules.repository import drift
lazy from checks.rules.repository.drift import Configuration
lazy from checks.rules.repository.policy import Policy
lazy from checks.runtime.schemas import Decoders


class Parse(Protocol):
    @staticmethod
    def __call__(file: str, /, *, text: str) -> Source: ...


class Findings(Protocol):
    @staticmethod
    def __call__(
        snapshot: drift.Snapshot,
        /,
        *,
        parsed: OrderedMapping[str, Source],
    ) -> Iterable[Issue]: ...


@final
@stateful
class Standard:
    configuration: Configuration
    drift: Callable[[drift.Snapshot], Result[FrozenList[Issue], Malformed]]
    wanted: Callable[[drift.Snapshot], Iterator[Wanted]]
    parse: Parse
    findings: Findings
    suppressions: Callable[[ExceptedSources], Iterable[Issue]]
    decoders: Decoders = DECODERS


def sources_of(
    standard: Standard,
    *,
    texts: OrderedMapping[str, str],
) -> OrderedMapping[str, Source]:
    return FrozenOrderedDict.of_pairs(
        (file, standard.parse(file, text=text))
        for file, text in texts.items()
        if policy.is_source(standard.configuration, file=PurePosixPath(file))
    )


def standard_wanted(
    asked: Policy,
    *,
    standard: Standard,
    found: OrderedMapping[str, str],
    records: Records,
) -> FrozenList[Wanted]:
    snapshot = policy.snapshot_of(asked, texts=found, records=records)
    return policy.wanted(
        asked,
        texts=found,
        records=records,
        configured=standard.wanted(snapshot),
    )


@do
def standard_run(
    asked: Policy,
    *,
    standard: Standard,
    found: OrderedMapping[str, str],
    held: Records,
) -> Steps[Outcome, Malformed]:
    snapshot = policy.snapshot_of(asked, texts=found, records=held)
    drifted = yield from standard.drift(snapshot)
    parsed = sources_of(standard, texts=snapshot.project)
    exceptions = policy.exceptions_of(found, records=held)
    judged = policy.Judged(
        drifted=drifted,
        parsed=parsed,
        sourced=FrozenList.of(standard.findings(snapshot, parsed=parsed)),
        suppressed=FrozenList.of(
            standard.suppressions(
                ExceptedSources(parsed=parsed, exceptions=exceptions),
            ),
        ),
    )
    return policy.run(asked, texts=found, records=held, judged=judged)


def policy_judged(
    asked: Policy,
    *,
    standard: Standard,
    found: OrderedMapping[str, str],
) -> Result[Outcome, Malformed]:
    held = staged(
        standard.decoders,
        want=partial(standard_wanted, asked, standard=standard, found=found),
    )
    return standard_run(asked, standard=standard, found=found, held=held)


@do
def policy_outcome(
    root: Path,
    *,
    asked: Policy,
    standard: Standard,
) -> Steps[Outcome, Malformed]:
    exceptions = yield from exceptions_at(root)
    found = yield from readable_texts(
        root,
        paths=policy.paths(asked, exceptions=exceptions),
    )
    outcome = yield from policy_judged(
        asked,
        standard=standard,
        found=FrozenOrderedDict.of_pairs(
            (path.as_posix(), text) for path, text in found.items()
        ),
    )
    return outcome


@step
def checked_policy(
    context: Context,
    *,
    standard: Standard,
    paths: Iterable[PurePosixPath],
    resolved: OrderedMapping[str, str] | None = None,
) -> Effect[Verdict]:
    asked = policy.asked(
        standard.configuration,
        standards=context.standards.as_posix(),
        files=paths,
        resolved=resolved,
        taken=context.snapshot,
    )
    judge = partial(
        policy_outcome,
        context.project,
        asked=asked,
        standard=standard,
    )
    return context >> ruled(check="exceptions", judge=judge)


def policed(
    context: Context,
    *,
    standard: Standard,
) -> Effect[Verdict]:
    paths = listed(context.snapshot, globs=("*",))
    return context >> checked_policy(standard=standard, paths=paths)


def shipped_standards(
    configuration: Configuration,
    *,
    standards: Path,
) -> Iterator[str]:
    home = Path(configuration.home) if configuration.home else standards
    return (
        (home / path).as_posix()
        for path in (*configuration.standards, *configuration.rule_folders)
    )
