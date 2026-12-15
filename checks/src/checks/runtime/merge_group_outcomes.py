from functools import cache
from itertools import pairwise
from os import environ
from pathlib import Path
from re import fullmatch
from subprocess import CalledProcessError
from typing import Final, Literal, final

from std.collections import FrozenList, FrozenOrderedSet
from std.decode import decoded_json
from std.record import record
from std.result import Err

from checks.runtime.process import run

MAIN: Final = "refs/heads/main"
SHA: Final = r"[0-9a-f]{40}"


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
        raise CalledProcessError(result.returncode, command)
    return result.stdout


def revision_of(line: str) -> Revision:
    match line.split():
        case [sha, parent, pull_head]:
            return Revision(sha=sha, parent=parent, pull_head=pull_head)
        case [sha, parent]:
            return Revision(sha=sha, parent=parent)
        case _:
            raise ValueError("expected a commit with one or two parents")


def first_parent_path(revisions: Revisions) -> FrozenList[Revision]:
    if any(not fullmatch(SHA, sha) for sha in (revisions.base, revisions.head)):
        raise ValueError("expected full commit identifiers")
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
        raise ValueError("the checkout does not contain the first-parent path")
    return FrozenList(reversed(commits))


def decode[T](text: str, schema: type[T]) -> T:
    result = decoded_json(text, schema)
    if isinstance(result, Err):
        raise TypeError(result.error.message)
    return result.value


def pull_requests(endpoint: str) -> FrozenList[PullRequest]:
    pages = decode(
        output("gh", "api", "--paginate", "--slurp", endpoint),
        FrozenList[FrozenList[PullRequest]],
    )
    requests = FrozenList(pr for page in pages for pr in page)
    if any(pr.number <= 0 for pr in requests):
        raise ValueError("GitHub returned a nonpositive pull request number")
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


def unique(numbers: FrozenList[int]) -> int | None:
    match numbers:
        case (number,):
            return number
        case ():
            return None
        case _:
            raise ValueError("a commit identifies more than one pull request")


def open_number(head: str, *, repository: str) -> int | None:
    return unique(
        FrozenList(pr.number for pr in opened(repository) if pr.head.sha == head)
    )


def queued_number(commit: Revision, *, repository: str) -> int:
    if commit.pull_head is None:
        raise ValueError("a merge group commit has no pull request parent")
    found = open_number(commit.pull_head, repository=repository)
    if found is None:
        raise ValueError("a merge parent does not identify an open pull request")
    return found


def associated(repository: str, *, sha: str) -> int | None:
    return unique(
        FrozenList(
            pr.number
            for pr in pull_requests(
                f"repos/{repository}/commits/{sha}/pulls?per_page=100"
            )
            if pr.merge_commit_sha == sha
            and pr.base.ref == "main"
            and pr.state == "closed"
            and pr.merged_at
        )
    )


def pushed_number(commit: Revision, *, repository: str) -> int | None:
    try:
        associated_number = associated(repository, sha=commit.sha)
    except CalledProcessError:
        if commit.pull_head is None:
            raise
        return open_number(commit.pull_head, repository=repository)
    if associated_number is not None or commit.pull_head is None:
        return associated_number
    # The push can arrive before GitHub updates the pull request metadata.
    return open_number(commit.pull_head, repository=repository)


def queued_revisions(payload: str) -> Revisions:
    group = decode(payload, QueueEvent).merge_group
    if group.base_ref != MAIN:
        raise ValueError("the merge group does not target main")
    return Revisions(base=group.base_sha, head=group.head_sha)


def pushed_revisions(payload: str) -> Revisions:
    push = decode(payload, PushEvent)
    if push.ref != MAIN:
        raise ValueError("the push does not target main")
    return Revisions(base=push.before, head=push.after)


def event_commits(revisions: Revisions) -> FrozenList[Revision]:
    if revisions.head != environ["GITHUB_SHA"] or (
        output("git", "rev-parse", "HEAD").strip() != revisions.head
    ):
        raise ValueError("the checkout does not match the verification event")
    return first_parent_path(revisions)


def resolve() -> FrozenOrderedSet[int]:
    payload = Path(environ["GITHUB_EVENT_PATH"]).read_text()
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
                if (number := pushed_number(commit, repository=repository)) is not None
            )
        case _:
            raise ValueError("expected a main push or merge group event")


def main() -> None:
    try:
        numbers = resolve()
    except (KeyError, TypeError, ValueError, CalledProcessError):
        print(
            "::warning::Could not resolve the pull requests for this revision. Verifying with main outcomes."
        )
        numbers = FrozenOrderedSet()
    scope = "merge/" + ",".join(map(str, numbers)) if numbers else "main"
    with Path(environ["GITHUB_OUTPUT"]).open("a") as result:
        _ = result.write(f"scope={scope}\n")


if __name__ == "__main__":
    main()
