import re
from typing import Final

from librarian.core.observations import Refused
from librarian.shell.results import Results
lazy from librarian.core.observations import Synced
lazy from std.collections import OrderedMapping

from checks.plan.host import NoteFailure
from checks.runtime.git import has_remote
lazy from checks.runtime.git import Repository

ORIGIN: Final = "origin"
SYNC: Final = "librarian notes sync"
USERINFO: Final = re.compile(r"(?<=://)[^/\s]+@")


def redacted(diagnostic: str) -> str:
    return USERINFO.sub("***@", diagnostic).strip()


def unrefused(found: Synced | Refused) -> NoteFailure | None:
    match found:
        case Refused(reason=reason):
            return NoteFailure(operation=SYNC, diagnostic=redacted(reason))
        case _:
            return None


def notes_fetched(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> NoteFailure | None:
    if not has_remote(repo, name=ORIGIN):
        return None
    results = Results(repository=repo, remote=ORIGIN, environment=environment)
    return unrefused(results.fetch())


def runs_fetched(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> NoteFailure | None:
    if not has_remote(repo, name=ORIGIN):
        return None
    results = Results(repository=repo, remote=ORIGIN, environment=environment)
    return unrefused(results.fetch_runs())


def notes_shared(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> NoteFailure | None:
    if not has_remote(repo, name=ORIGIN):
        return None
    results = Results(repository=repo, remote=ORIGIN, environment=environment)
    return unrefused(results.sync())
