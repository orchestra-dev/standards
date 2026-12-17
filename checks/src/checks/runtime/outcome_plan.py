from pathlib import Path

from std.result import Err, Ok

from checks.runtime.git import git, repository, resolved, top
lazy from checks.runtime.shell import Shell


def clean_commit(shell: Shell, *, commit: str) -> bool:
    directory: Path = shell.folder
    match repository(directory):
        case Err():
            return False
        case Ok(repo):
            if repo.is_bare:
                return False
            root: Path = top(repo)
            if (
                directory.resolve() != root.resolve()
                or commit != resolved(directory, revision="HEAD")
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
        directory=directory.as_posix(),
    )
    if status.returncode != 0 or status.stdout:
        return False
    flags = git(
        shell.environment,
        "-c",
        "core.quotePath=true",
        "ls-files",
        "-v",
        directory=directory.as_posix(),
    )
    hidden_from_status = any(
        line[:1].islower() or line.startswith("S ")
        for line in flags.stdout.splitlines()
    )
    return flags.returncode == 0 and not hidden_from_status
