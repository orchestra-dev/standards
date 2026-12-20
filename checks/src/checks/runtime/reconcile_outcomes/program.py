from functools import cache
from os import environ
from pathlib import Path
from re import fullmatch
from sys import executable, stderr
from tempfile import TemporaryDirectory
from typing import Final, TypedDict, final

from std.codec import JsonValue
from std.collections import FrozenList, FrozenOrderedSet
from std.record import record
from std.result import Ok
lazy from std.collections import OrderedSequence

from checks.plan.queue import SHA, CommandError, ResolutionError
from checks.runtime.git import repository, top
from checks.runtime.installed_tools import standards
from checks.runtime.merge_group_outcomes.program import (
    decode,
    workflow_value,
)
from checks.runtime.notes import redacted
from checks.runtime.process import run
from checks.runtime.reconcile_outcomes import queue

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


@final
@record
class UnmergedPull:
    pass


@final
@record
class MergedPull:
    merge_commit_sha: str | None


type ClosedPull = UnmergedPull | MergedPull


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
    listed = refs.splitlines()
    return FrozenOrderedSet(map(pull_number, listed))


def closed_pull(number: int, *, repository: str) -> ClosedPull | None:
    fields = decode(
        command("gh", "api", f"repos/{repository}/pulls/{number}"),
        PullRequestFields,
    )
    if fields.get("state") != "closed":
        return None
    if fields.get("merged"):
        return MergedPull(merge_commit_sha=fields.get("merge_commit_sha"))
    return UnmergedPull()


def closed() -> OrderedSequence[tuple[int, ClosedPull]]:
    repository = workflow_value("GITHUB_REPOSITORY")
    return FrozenList(
        (number, pull)
        for number in scopes()
        if (pull := closed_pull(number, repository=repository)) is not None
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
    verified = path.parent / "verification.json"
    importing = environ.get("STANDARDS_IMPORT_QUEUE") == "enabled"
    arguments = ("--verification-keys", str(verified)) if importing else ()
    text = command(
        executable, "-I", "-m", "checks", "outcome-plan", revision, *arguments
    )
    _ = path.write_text(text, encoding="utf-8")
    if importing:
        queue.import_passes(path, verified=verified, revision=revision)


def historical_project(worktree: Path, *, project: Path, source: Path) -> Path:
    current = repository(project)
    checkout = repository(source)
    match current, checkout:
        case Ok(current_repo), Ok(checkout_repo):
            repository_root: Path = top(current_repo)
            root = repository_root.resolve()
            checkout_root: Path = top(checkout_repo)
            if checkout_root.resolve() == root:
                return worktree / source.relative_to(root) / "checks"
        case _:
            pass
    return source / "checks"


def plan_merge(path: Path, *, revision: str) -> None:
    if not fullmatch(SHA, revision):
        raise ResolutionError(message="GitHub returned an invalid merge commit")
    complete_history()
    _ = command("git", "merge-base", "--is-ancestor", revision, "HEAD")
    worktree = path.parent / "merge-tree"
    _ = command("git", "worktree", "add", "--detach", str(worktree), revision)
    try:
        project = historical_project(
            worktree, project=Path.cwd(), source=standards()
        )
        text = command(
            *UV,
            str(project),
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
    pull: MergedPull,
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
    pulls: OrderedSequence[tuple[int, ClosedPull]],
) -> OrderedSequence[tuple[int, MergedPull]]:
    for number, pull in pulls:
        match pull:
            case UnmergedPull():
                librarian("retire", str(number))
            case _:
                pass
    return FrozenList(
        (number, pull) for number, pull in pulls if isinstance(pull, MergedPull)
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
        main_plan = Path(folder) / "main-plan.json"
        plan_main(main_plan, revision=revision)
        if not promoted:
            librarian("publish", str(main_plan))
            return
        for number, pull in promoted:
            promote(number, pull, main_plan=main_plan, revision=revision)
