import re
from typing import Final, final

import std.record
from librarian.core.observations import Refused
from librarian.shell.infrastructure.notes import (
    KINDS,
    OUTCOME_REVISION,
    OUTCOME_SCOPE,
    RUNS,
    fetched,
    sync,
)
from std.collections import FrozenList, FrozenOrderedDict
lazy from librarian.core.observations import Kind, Synced
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.runtime.git import has_remote
lazy from checks.runtime.git import Repository

ORIGIN: Final = "origin"
SYNC: Final = "librarian notes sync"
USERINFO: Final = re.compile(r"(?<=://)[^/\s]+@")


@final
@std.record.record
class Failure:
    operation: str
    diagnostic: str


def redacted(diagnostic: str) -> str:
    return USERINFO.sub("***@", diagnostic).strip()


def unrefused(found: Synced | Refused) -> Failure | None:
    match found:
        case Refused(reason=reason):
            return Failure(operation=SYNC, diagnostic=redacted(reason))
        case _:
            return None


def received(
    repo: Repository,
    *,
    kinds: OrderedSequence[Kind],
    environment: OrderedMapping[str, str],
) -> Failure | None:
    if not has_remote(repo, name=ORIGIN):
        return None
    found = fetched(repo, kinds=kinds, remote=ORIGIN, environment=environment)
    return unrefused(found)


def notes_fetched(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Failure | None:
    return received(repo, kinds=FrozenList(KINDS), environment=environment)


def runs_fetched(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Failure | None:
    unscoped = FrozenOrderedDict(
        (name, value)
        for name, value in environment.items()
        if name not in {OUTCOME_SCOPE, OUTCOME_REVISION}
    )
    return received(repo, kinds=FrozenList((RUNS,)), environment=unscoped)


def notes_shared(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Failure | None:
    if not has_remote(repo, name=ORIGIN):
        return None
    shared = sync(repo, kinds=KINDS, remote=ORIGIN, environment=environment)
    return unrefused(shared)
