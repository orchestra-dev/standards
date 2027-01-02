import re
from typing import Final, Never

from librarian.core.observations import Refused
from librarian.shell.results import Results
from std.effect import settled
from std.result import Ok
from std.stream import step
lazy from librarian.core.observations import Synced
lazy from std.collections import OrderedMapping
lazy from std.effect import Effect, Environment

from checks.plan.host import NoteFailure
from checks.runtime.git import has_remote
lazy from checks.runtime.git import Repository

type Noting = Effect[NoteFailure | None, Never, Environment]

NOTHING: Final = settled(Ok(None))
ORIGIN: Final = "origin"
SYNC: Final = "librarian notes-sync"
USERINFO: Final = re.compile(r"(?<=://)[^/\s]+@")


def redacted(diagnostic: str) -> str:
    return USERINFO.sub("***@", diagnostic).strip()


@step
def unrefused(found: Synced | Refused) -> NoteFailure | None:
    match found:
        case Refused(reason=reason):
            return NoteFailure(operation=SYNC, diagnostic=redacted(reason))
        case _:
            return None


def origin(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Results | None:
    if not has_remote(repo, name=ORIGIN):
        return None
    return Results(repository=repo, remote=ORIGIN, environment=environment)


def notes_fetched(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Noting:
    results = origin(repo, environment=environment)
    return results.fetch() >> unrefused if results is not None else NOTHING


def runs_fetched(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Noting:
    results = origin(repo, environment=environment)
    return results.fetch_runs() >> unrefused if results is not None else NOTHING


def notes_shared(
    repo: Repository,
    *,
    environment: OrderedMapping[str, str],
) -> Noting:
    results = origin(repo, environment=environment)
    return results.sync() >> unrefused if results is not None else NOTHING
