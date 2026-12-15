from enum import Enum, auto
from functools import cache
from pathlib import Path
from re import fullmatch
from sys import executable, stderr
from tempfile import TemporaryDirectory
from typing import Final, TypedDict, final

from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.schema import JsonValue
lazy from std.collections import OrderedSequence

from checks.runtime.merge_group_outcomes import (
    SHA,
    CommandError,
    ResolutionError,
    decode,
    workflow_value,
)
from checks.runtime.notes import redacted
from checks.runtime.pins import standards
from checks.runtime.process import run

PR_REF: Final = r"refs/notes/librarian-outcomes-pr/([1-9][0-9]*)"
UV: Final = (
    "uv",
    "run",
    "--frozen",
    "-q",
    "--all-packages",
    "--project",
)


class PullRequestFields(TypedDict, extra_items=JsonValue):
    state: str
    merged: bool
    merge_commit_sha: str | None


class MergeState(Enum):
    MERGED = auto()
    UNMERGED = auto()


@final
@record
class PullRequest:
    state: str
    merge: MergeState
    merge_commit_sha: str | None


def command(program: str, *arguments: str, cwd: str | None = None) -> str:
    result = run(program, *arguments, cwd=cwd)
    if result.returncode:
        _ = stderr.write(f"{redacted(result.stderr)}\n")
        raise CommandError(command=program)
    return result.stdout


def remote(*arguments: str) -> str:
    return command(
        "git", "-c", "credential.helper=!gh auth git-credential", *arguments
    )


def pull_number(line: str) -> int:
    match line.split():
        case [_, ref] if found := fullmatch(PR_REF, ref):
            (number,) = found.groups()
            return int(number)
        case _:
            raise ResolutionError(
                message="GitHub returned an invalid outcome ref"
            )


def scopes() -> FrozenOrderedSet[int]:
    refs = remote(
        "ls-remote", "--refs", "origin", "refs/notes/librarian-outcomes-pr/*"
    )
    return FrozenOrderedSet(map(pull_number, refs.splitlines()))


def pull_request(number: int, *, repository: str) -> PullRequest:
    fields = decode(
        command("gh", "api", f"repos/{repository}/pulls/{number}"),
        PullRequestFields,
    )
    return PullRequest(
        state=fields.get("state"),
        merge=MergeState.MERGED
        if fields.get("merged")
        else MergeState.UNMERGED,
        merge_commit_sha=fields.get("merge_commit_sha"),
    )


def closed() -> OrderedSequence[tuple[int, PullRequest]]:
    repository = workflow_value("GITHUB_REPOSITORY")
    return FrozenList(
        (number, pull)
        for number in scopes()
        if (pull := pull_request(number, repository=repository)).state
        == "closed"
    )


def librarian(*arguments: str) -> None:
    _ = command(executable, "-I", "-m", "librarian", "notes", *arguments)


@cache
def complete_history() -> None:
    if command("git", "rev-parse", "--is-shallow-repository").strip() == "true":
        _ = remote(
            "fetch", "--unshallow", "--no-tags", "origin", "refs/heads/main"
        )


def plan_main(path: Path, *, revision: str) -> None:
    text = command(executable, "-I", "-m", "checks", "outcome-plan", revision)
    _ = path.write_text(text, encoding="utf-8")


def historical_project(worktree: Path) -> Path:
    source = standards()
    current = Path.cwd().resolve()
    home = (
        worktree / source.relative_to(current)
        if source.is_relative_to(current)
        else source
    )
    return home / "checks"


def plan_merge(path: Path, *, revision: str) -> None:
    if not fullmatch(SHA, revision):
        raise ResolutionError(message="GitHub returned an invalid merge commit")
    complete_history()
    _ = command("git", "merge-base", "--is-ancestor", revision, "HEAD")
    worktree = path.parent / "merge-tree"
    _ = command("git", "worktree", "add", "--detach", str(worktree), revision)
    try:
        text = command(
            *UV,
            str(historical_project(worktree)),
            "python",
            "-I",
            "-m",
            "checks",
            "outcome-plan",
            revision,
            cwd=str(worktree),
        )
        _ = path.write_text(text, encoding="utf-8")
    finally:
        _ = command("git", "worktree", "remove", "--force", str(worktree))


def promote(
    number: int,
    pull: PullRequest,
    *,
    main_plan: Path,
    revision: str,
) -> None:
    if pull.merge_commit_sha is None:
        raise ResolutionError(
            message="a merged pull request has no merge commit"
        )
    merge_plan = (
        main_plan
        if pull.merge_commit_sha == revision
        else (main_plan.parent / "merge-plan.json")
    )
    if merge_plan != main_plan:
        plan_merge(merge_plan, revision=pull.merge_commit_sha)
    librarian(
        "publish",
        str(main_plan),
        "--promote",
        str(number),
        "--merge-plan",
        str(merge_plan),
    )


def merged_pulls(
    pulls: OrderedSequence[tuple[int, PullRequest]],
) -> OrderedSequence[tuple[int, PullRequest]]:
    for number, pull in pulls:
        if pull.merge is MergeState.UNMERGED:
            librarian("retire", str(number))
    return FrozenList(
        (number, pull)
        for number, pull in pulls
        if pull.merge is MergeState.MERGED
    )


def main() -> None:
    promoted = merged_pulls(closed())
    if not promoted and workflow_value("GITHUB_EVENT_NAME") not in {
        "push",
        "workflow_dispatch",
    }:
        return
    revision = command("git", "rev-parse", "HEAD").strip()
    with TemporaryDirectory() as folder:
        main_plan = Path(folder, "main-plan.json")
        plan_main(main_plan, revision=revision)
        if not promoted:
            librarian("publish", str(main_plan))
            return
        for number, pull in promoted:
            promote(number, pull, main_plan=main_plan, revision=revision)


if __name__ == "__main__":
    main()
