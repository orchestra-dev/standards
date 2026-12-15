from pathlib import Path

from std.result import Err

from checks.runtime.git import git, repository, resolved, top
lazy from checks.runtime.shell import Shell


def clean_commit(shell: Shell, *, commit: str) -> bool:
    repo = repository(shell.folder)
    if (
        isinstance(repo, Err)
        or repo.value.is_bare
        or Path(shell.folder).resolve() != Path(top(repo.value)).resolve()
        or commit != resolved(shell.folder, revision="HEAD")
    ):
        return False
    status = git(
        shell.environment,
        "-c",
        "core.quotePath=true",
        "-c",
        "core.filemode=true",
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
        directory=shell.folder,
    )
    if status.returncode != 0 or status.stdout:
        return False
    flags = git(
        shell.environment,
        "-c",
        "core.quotePath=true",
        "ls-files",
        "-v",
        directory=shell.folder,
    )
    # A sparse or assume-unchanged entry can hide a worktree change from status.
    return flags.returncode == 0 and not any(
        line[:1].islower() or line.startswith("S ")
        for line in flags.stdout.splitlines()
    )
