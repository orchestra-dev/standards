import re
from typing import Final, final
lazy from collections.abc import Iterable, Mapping

import std.record
from librarian.core.observations import Refused
from librarian.shell.infrastructure.notes import RECORDINGS, fetched, sync
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.observations import Synced

from checks.plan.declaration import Invocation
from checks.runtime.git import (
    IDENTITY,
    SWAP_PATIENCE,
    Notes,
    annotate,
    annotated,
    has_remote,
    top,
)
from checks.runtime.process import SUBPROCESSES
lazy from checks.plan.declaration import Finished, Tools
lazy from checks.runtime.git import Repository

REF: Final = "refs/notes/checks"
FETCHED: Final = "refs/notes/origin/checks"
REFSPEC: Final = f"+{REF}:{FETCHED}"
UNION: Final = "cat_sort_uniq"
ORIGIN: Final = "origin"
SYNC: Final = "librarian notes sync"
PUSH_ATTEMPTS: Final = 3
REF_ABSENT: Final = 2
KEY: Final = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
OBJECT_NAME: Final = 40
USERINFO: Final = re.compile(r"(?<=://)[^/\s]+@")


@final
@std.record.record
class Failure:
    operation: str
    diagnostic: str


def redacted(diagnostic: str) -> str:
    return USERINFO.sub("***@", diagnostic).strip()


def git(
    repo: Repository,
    *arguments: str,
    environment: Mapping[str, str],
    tools: Tools,
) -> Finished:
    argv = FrozenList(("git", *IDENTITY, *arguments))
    return tools.run(
        Invocation(argv=argv, cwd=top(repo), env=FrozenOrderedDict(environment))
    )


def attempt(
    repo: Repository,
    *arguments: str,
    environment: Mapping[str, str],
    tools: Tools,
    operation: str,
) -> Failure | None:
    done = git(repo, *arguments, environment=environment, tools=tools)
    if done.status == 0:
        return None
    return Failure(
        operation=f"git {operation}", diagnostic=redacted(done.stderr.decode())
    )


def has_origin(repo: Repository) -> bool:
    return has_remote(repo, name="origin")


def lookup(repo: Repository) -> FrozenList[str] | None:
    return annotated(repo, ref=REF)


def unpushed(repo: Repository) -> FrozenList[str]:
    held = FrozenOrderedSet(annotated(repo, ref=FETCHED) or ())
    return FrozenList(key for key in lookup(repo) or () if key not in held)


def described(repo: Repository, *, key: str) -> str:
    return ", ".join(repo.lookup_note(key, REF).message.splitlines())


def note_name(key: str) -> str | None:
    return key[:OBJECT_NAME] if KEY.fullmatch(key) else None


def record(
    repo: Repository,
    *,
    message: str,
    passes: Iterable[tuple[str, str]],
    patience: float = SWAP_PATIENCE,
) -> FrozenList[str]:
    texts = FrozenOrderedDict(
        (name, f"{text}\n")
        for key, text in passes
        if (name := note_name(key)) is not None
    )
    notes = Notes(ref=REF, message=f"{message}\n", texts=texts)
    if not texts or not annotate(repo, notes=notes, patience=patience):
        return FrozenList()
    return FrozenList(texts)


def probed(
    repo: Repository,
    *,
    environment: Mapping[str, str],
    tools: Tools,
    failed: Failure,
) -> Failure | None:
    probe = git(
        repo,
        "ls-remote",
        "--exit-code",
        "origin",
        REF,
        environment=environment,
        tools=tools,
    )
    if probe.status == REF_ABSENT:
        return None
    told = (failed.diagnostic, redacted(probe.stderr.decode()))
    return Failure(
        operation=failed.operation, diagnostic="\n".join(filter(None, told))
    )


def fetch(
    repo: Repository,
    *,
    environment: Mapping[str, str],
    absent_ok: bool = False,
    tools: Tools = SUBPROCESSES,
) -> Failure | None:
    if not has_origin(repo):
        return None
    failed = attempt(
        repo,
        "fetch",
        "origin",
        REFSPEC,
        environment=environment,
        tools=tools,
        operation="fetch",
    )

    if failed is not None:
        return (
            probed(repo, environment=environment, tools=tools, failed=failed)
            if absent_ok
            else failed
        )
    merge = ("notes", f"--ref={REF}", "merge", "-q", "-s", UNION, FETCHED)
    return attempt(
        repo,
        *merge,
        environment=environment,
        tools=tools,
        operation="notes merge",
    )


def pushed(
    repo: Repository,
    *,
    environment: Mapping[str, str],
    tools: Tools,
    attempts: int,
) -> Failure | None:
    failed = attempt(
        repo,
        "push",
        "origin",
        REF,
        environment=environment,
        tools=tools,
        operation="push",
    )
    if failed is None:
        return None
    _ = fetch(repo, environment=environment, tools=tools)
    if attempts > 1:
        return pushed(
            repo, environment=environment, tools=tools, attempts=attempts - 1
        )
    return failed


def push(
    repo: Repository,
    *,
    environment: Mapping[str, str],
    attempts: int = PUSH_ATTEMPTS,
    tools: Tools = SUBPROCESSES,
) -> Failure | None:
    if not has_origin(repo):
        return None
    return pushed(repo, environment=environment, tools=tools, attempts=attempts)


def unrefused(found: Synced | Refused) -> Failure | None:
    match found:
        case Refused(reason=reason):
            return Failure(operation=SYNC, diagnostic=redacted(reason))
        case _:
            return None


def recordings_fetched(
    repo: Repository, *, environment: Mapping[str, str]
) -> Failure | None:
    if not has_origin(repo):
        return None
    found = fetched(
        repo, kinds=(RECORDINGS,), remote=ORIGIN, environment=environment
    )
    return unrefused(found)


def recordings_shared(
    repo: Repository, *, environment: Mapping[str, str]
) -> Failure | None:
    if not has_origin(repo):
        return None
    shared = sync(
        repo, kinds=(RECORDINGS,), remote=ORIGIN, environment=environment
    )
    return unrefused(shared)
