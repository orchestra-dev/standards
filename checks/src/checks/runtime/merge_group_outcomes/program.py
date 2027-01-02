from functools import cache
from itertools import pairwise
from os import environ
from pathlib import Path
from re import fullmatch
from sys import stdout
from typing import final

from std.codec import Json
from std.collections import FrozenList, FrozenOrderedSet
from std.command import Argv, executed
from std.record import record
from std.result import Err, Ok, Result, catching
from std.runtime import run
from std.schema import Malformed
lazy from std.collections import OrderedSequence, OrderedSet

from checks.plan.queue import MAIN, SHA, CommandError, ResolutionError


@final
@record
class Revisions:
    base: str
    head: str


@final
@record(unknown="ignore")
class MergeGroup:
    base_ref: str
    base_sha: str
    head_sha: str


@final
@record(unknown="ignore")
class QueueEvent:
    merge_group: MergeGroup


@final
@record(unknown="ignore")
class PushEvent:
    ref: str
    before: str
    after: str


@final
@record(unknown="ignore")
class Head:
    sha: str


@final
@record(unknown="ignore")
class Base:
    ref: str


@final
@record(unknown="ignore")
class Stack:
    base: Base


@final
@record(unknown="ignore")
class PullRequest:
    number: int
    head: Head
    base: Base
    state: str
    merge_commit_sha: str | None
    merged_at: str | None
    stack: Stack | None = None

    def lands_on(self, branch: str) -> bool:
        target = self.stack.base if self.stack is not None else self.base
        return target.ref == branch


@final
@record
class Revision:
    sha: str
    parent: str
    pull_head: str | None = None


def output(program: str, *arguments: str) -> str:
    match Argv.of(program, *arguments) >> executed > run:
        case Err(error):
            raise error
        case Ok(done) if done.status == 0:
            return done.stdout.decode()
        case _:
            raise CommandError(command=program)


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
    commits = FrozenList.of(map(revision_of, lines))
    if not commits:
        raise ResolutionError(
            message="the checkout does not contain the first-parent path"
        )
    first = next(iter(commits))
    last = next(reversed(commits))
    if (
        first.sha != revisions.head
        or last.parent != revisions.base
        or any(newer.parent != older.sha for newer, older in pairwise(commits))
    ):
        raise ResolutionError(
            message="the checkout does not contain the first-parent path"
        )
    return FrozenList.of(reversed(commits))


def decoded_payload[T](text: str, schema: type[T], /) -> Result[T, Malformed]:
    return Json(schema).parse(text)


def decode[T](text: str, schema: type[T]) -> T:
    match decoded_payload(text, schema):
        case Err():
            raise ResolutionError(
                message="GitHub returned malformed verification data"
            )
        case found:
            return found.value


def pull_requests(endpoint: str) -> FrozenList[PullRequest]:
    pages = decode(
        output("gh", "api", "--paginate", "--slurp", endpoint),
        FrozenList[FrozenList[PullRequest]],
    )
    requests = FrozenList.of(pr for page in pages for pr in page)
    if any(
        pr.number <= 0 or pr.state not in {"open", "closed"} for pr in requests
    ):
        raise ResolutionError(
            message="GitHub returned an invalid pull request number or state"
        )
    return requests


@cache
def opened(repository: str) -> OrderedSequence[PullRequest]:
    return FrozenList.of(
        pr
        for pr in pull_requests(
            f"repos/{repository}/pulls?state=open&per_page=100"
        )
        if pr.state == "open" and pr.lands_on("main")
    )


def unique(numbers: OrderedSequence[int]) -> int | None:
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
        FrozenList.of(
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


@catching(CommandError)
def associated(repository: str, *, sha: str) -> int | None:
    requests = pull_requests(
        f"repos/{repository}/commits/{sha}/pulls?per_page=100"
    )
    return unique(
        FrozenList.of(pr.number for pr in requests if merged_as(pr, sha=sha))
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
    match associated(repository, sha=commit.sha):
        case Err(failure):
            return from_merge_parent(
                commit, repository=repository, failure=failure
            )
        case found:
            return found.value or from_merge_parent(
                commit, repository=repository
            )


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


def workflow_value(name: str) -> str:
    if value := environ.get(name):
        return value
    raise ResolutionError(message=f"{name} is missing from the workflow")


def event_commits(revisions: Revisions) -> FrozenList[Revision]:
    if revisions.head != workflow_value("GITHUB_SHA") or (
        output("git", "rev-parse", "HEAD").strip() != revisions.head
    ):
        raise ResolutionError(
            message="the checkout does not match the verification event"
        )
    return first_parent_path(revisions)


def resolve() -> OrderedSet[int]:
    payload = Path(workflow_value("GITHUB_EVENT_PATH")).read_text(
        encoding="utf-8"
    )
    repository = workflow_value("GITHUB_REPOSITORY")
    match workflow_value("GITHUB_EVENT_NAME"):
        case "merge_group":
            return FrozenOrderedSet.of(
                queued_number(commit, repository=repository)
                for commit in event_commits(queued_revisions(payload))
            )
        case "push":
            return FrozenOrderedSet.of(
                number
                for commit in event_commits(pushed_revisions(payload))
                if (number := pushed_number(commit, repository=repository))
                is not None
            )
        case _:
            raise ResolutionError(
                message="expected a main push or merge group event"
            )


def write_scope(numbers: OrderedSequence[int]) -> None:
    scope = "merge/" + ",".join(map(str, numbers)) if numbers else "main"
    with Path(workflow_value("GITHUB_OUTPUT")).open(
        "a", encoding="utf-8"
    ) as result:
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
    match catching(KeyError, CommandError, ResolutionError)(resolve)():
        case Err(failure):
            fallback(failure)
        case found:
            write_scope(FrozenList.of(found.value))
