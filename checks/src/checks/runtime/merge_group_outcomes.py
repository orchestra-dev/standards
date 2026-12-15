from functools import cache
from itertools import pairwise
from os import environ
from pathlib import Path
from re import fullmatch
from sys import stdout
from typing import Final, Literal, final
lazy from collections.abc import Sequence

from pydantic import TypeAdapter, ValidationError
from std.collections import FrozenList, FrozenOrderedSet
from std.record import error, record

from checks.runtime.process import run

MAIN: Final = "refs/heads/main"
SHA: Final = r"[0-9a-f]{40}"


@final
@error
class ResolutionError(Exception):
    message: str


@final
@error
class CommandError(Exception):
    command: str


@final
@record
class Revisions:
    base: str
    head: str


@final
@record
class MergeGroup:
    base_ref: str
    base_sha: str
    head_sha: str


@final
@record
class QueueEvent:
    merge_group: MergeGroup


@final
@record
class PushEvent:
    ref: str
    before: str
    after: str


@final
@record
class Head:
    sha: str


@final
@record
class Base:
    ref: str


@final
@record
class PullRequest:
    number: int
    head: Head
    base: Base
    state: Literal["open", "closed"]
    merge_commit_sha: str | None
    merged_at: str | None


@final
@record
class Revision:
    sha: str
    parent: str
    pull_head: str | None = None


def output(*command: str) -> str:
    result = run(*command)
    if result.returncode:
        raise CommandError(command=command[0])
    return result.stdout


def revision_of(line: str) -> Revision:
    match line.split():
        case [sha, parent, pull_head]:
            return Revision(sha=sha, parent=parent, pull_head=pull_head)
        case [sha, parent]:
            return Revision(sha=sha, parent=parent)
        case _:
            raise ResolutionError(
                message="expected a commit with one or two parents"
            )


def first_parent_path(revisions: Revisions) -> FrozenList[Revision]:
    if any(not fullmatch(SHA, sha) for sha in (revisions.base, revisions.head)):
        raise ResolutionError(message="expected full commit identifiers")
    lines = output(
        "git",
        "rev-list",
        "--first-parent",
        "--parents",
        f"{revisions.base}..{revisions.head}",
    ).splitlines()
    commits = FrozenList(map(revision_of, lines))
    if (
        not commits
        or commits[0].sha != revisions.head
        or commits[-1].parent != revisions.base
        or any(newer.parent != older.sha for newer, older in pairwise(commits))
    ):
        raise ResolutionError(
            message="the checkout does not contain the first-parent path"
        )
    return FrozenList(reversed(commits))


def decode[T](text: str, schema: type[T]) -> T:
    try:
        return TypeAdapter(schema).validate_json(
            text, strict=True, extra="ignore"
        )
    except ValidationError as failure:
        raise ResolutionError(
            message="GitHub returned malformed verification data"
        ) from failure


def pull_requests(endpoint: str) -> FrozenList[PullRequest]:
    pages = decode(
        output("gh", "api", "--paginate", "--slurp", endpoint),
        Sequence[Sequence[PullRequest]],
    )
    requests = FrozenList(pr for page in pages for pr in page)
    if any(pr.number <= 0 for pr in requests):
        raise ResolutionError(
            message="GitHub returned a nonpositive pull request number"
        )
    return requests


@cache
def opened(repository: str) -> FrozenList[PullRequest]:
    return FrozenList(
        pr
        for pr in pull_requests(
            f"repos/{repository}/pulls?state=open&base=main&per_page=100"
        )
        if pr.state == "open" and pr.base.ref == "main"
    )


def unique(numbers: Sequence[int]) -> int | None:
    match numbers:
        case (number,):
            return number
        case ():
            return None
        case _:
            raise ResolutionError(
                message="a commit identifies more than one pull request"
            )


def open_number(head: str, *, repository: str) -> int | None:
    return unique(
        FrozenList(
            pr.number for pr in opened(repository) if pr.head.sha == head
        )
    )


def queued_number(commit: Revision, *, repository: str) -> int:
    if commit.pull_head is None:
        raise ResolutionError(
            message="a merge group commit has no pull request parent"
        )
    found = open_number(commit.pull_head, repository=repository)
    if found is None:
        raise ResolutionError(
            message="a merge parent does not identify an open pull request"
        )
    return found


def merged_as(pull: PullRequest, *, sha: str) -> bool:
    return (
        pull.merge_commit_sha == sha
        and pull.base.ref == "main"
        and pull.state == "closed"
        and pull.merged_at is not None
    )


def associated(repository: str, *, sha: str) -> int | None:
    requests = pull_requests(
        f"repos/{repository}/commits/{sha}/pulls?per_page=100"
    )
    return unique(
        FrozenList(pr.number for pr in requests if merged_as(pr, sha=sha))
    )


def from_merge_parent(
    commit: Revision,
    *,
    repository: str,
    failure: CommandError | None = None,
) -> int | None:
    if commit.pull_head is not None:
        return open_number(commit.pull_head, repository=repository)
    if failure is not None:
        raise failure
    return None


def pushed_number(commit: Revision, *, repository: str) -> int | None:
    try:
        associated_number = associated(repository, sha=commit.sha)
    except CommandError as failure:
        return from_merge_parent(commit, repository=repository, failure=failure)
    return associated_number or from_merge_parent(commit, repository=repository)


def queued_revisions(payload: str) -> Revisions:
    group = decode(payload, QueueEvent).merge_group
    if group.base_ref != MAIN:
        raise ResolutionError(message="the merge group does not target main")
    return Revisions(base=group.base_sha, head=group.head_sha)


def pushed_revisions(payload: str) -> Revisions:
    push = decode(payload, PushEvent)
    if push.ref != MAIN:
        raise ResolutionError(message="the push does not target main")
    return Revisions(base=push.before, head=push.after)


def event_commits(revisions: Revisions) -> FrozenList[Revision]:
    if revisions.head != environ["GITHUB_SHA"] or (
        output("git", "rev-parse", "HEAD").strip() != revisions.head
    ):
        raise ResolutionError(
            message="the checkout does not match the verification event"
        )
    return first_parent_path(revisions)


def resolve() -> FrozenOrderedSet[int]:
    payload = Path(environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")
    repository = environ["GITHUB_REPOSITORY"]
    match environ["GITHUB_EVENT_NAME"]:
        case "merge_group":
            return FrozenOrderedSet(
                queued_number(commit, repository=repository)
                for commit in event_commits(queued_revisions(payload))
            )
        case "push":
            return FrozenOrderedSet(
                number
                for commit in event_commits(pushed_revisions(payload))
                if (number := pushed_number(commit, repository=repository))
                is not None
            )
        case _:
            raise ResolutionError(
                message="expected a main push or merge group event"
            )


def write_scope(numbers: Sequence[int]) -> None:
    scope = "merge/" + ",".join(map(str, numbers)) if numbers else "main"
    with Path(environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as result:
        _ = result.write(f"scope={scope}\n")


def fallback(failure: Exception) -> None:
    match failure:
        case ResolutionError(message=message):
            detail = message
        case CommandError(command=command):
            detail = f"{command} could not resolve the pull requests"
        case _:
            detail = "Could not resolve the pull requests for this revision"
    _ = stdout.write(f"::warning::{detail}. Verifying with main outcomes.\n")
    write_scope(FrozenList())


def main() -> None:
    try:
        numbers = resolve()
    except (
        KeyError,
        CommandError,
        ResolutionError,
    ) as failure:
        fallback(failure)
        return
    write_scope(FrozenList(numbers))


if __name__ == "__main__":
    main()
