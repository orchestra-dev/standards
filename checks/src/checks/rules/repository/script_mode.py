from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from shlex import quote
from typing import Final, final
lazy from collections.abc import Iterable

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
lazy from std.collections import OrderedMapping

from checks.base import ast_grep, values
from checks.base.exceptions import MODE, SHELL_SCRIPT, YAML_CONFIG
from checks.base.items import UNNAMED
from checks.base.stale import Finding, reported, stale_exceptions
lazy from checks.base.exceptions import Exceptions, Issue
lazy from checks.base.git_index import File
lazy from checks.base.values import Outcome


@final
@record
class Modes:
    index: FrozenList[File]
    scripts: FrozenOrderedSet[PurePosixPath]
    worktree: FrozenList[File]
    worktree_scripts: FrozenOrderedSet[PurePosixPath]
    shebangs: FrozenOrderedDict[PurePosixPath, str]


SHELL_SUFFIXES: Final = FrozenOrderedSet((
    ".sh",
    ".bash",
    ".zsh",
    ".ksh",
    ".fish",
))
SHELLS: Final = FrozenOrderedSet((
    "sh",
    "bash",
    "zsh",
    "dash",
    "ksh",
    "ash",
    "fish",
))


def violations(
    files: Iterable[File],
    *,
    scripts: OrderedSet[PurePosixPath],
) -> OrderedSet[PurePosixPath]:
    return FrozenOrderedSet(
        file.path
        for file in files
        if file.mode == "100644" and file.path in scripts
    )


def advice(
    path: PurePosixPath,
    *,
    staged: OrderedSet[PurePosixPath],
    unstaged: OrderedSet[PurePosixPath],
) -> str:
    commands = (
        ("chmod +x", path in unstaged),
        ("git update-index --chmod=+x", path in staged),
    )
    fix = " and ".join(
        f"`{command} -- {quote(path.as_posix())}`"
        for command, needed in commands
        if needed
    )
    return f"starts with `#!/` but is not executable; fix: run {fix} from the repository root"


def runs_in_shell(shebang: str) -> bool:
    names = (
        PurePosixPath(word).name for word in shebang.removeprefix("#!").split()
    )
    interpreter = FrozenList(
        name for name in names if name != "env" and not name.startswith("-")
    )[:1]
    return any(name in SHELLS for name in interpreter)


def shell_scripts(
    files: Iterable[File],
    *,
    shebangs: OrderedMapping[PurePosixPath, str],
) -> OrderedSet[PurePosixPath]:
    shebanged = FrozenOrderedSet(
        path for path, shebang in shebangs.items() if runs_in_shell(shebang)
    )
    return FrozenOrderedSet(
        file.path
        for file in files
        if file.path.suffix in SHELL_SUFFIXES or file.path in shebanged
    )


SHELL_ADVICE: Final = (
    "is a shell script; fix: rewrite it in Python, or, if it can't apply, a"
    f" `{SHELL_SCRIPT}` exception with its reason"
)


YAML_SUFFIXES: Final = FrozenOrderedSet((".yml", ".yaml"))
ISSUE_TEMPLATES: Final = PurePosixPath(".github") / "ISSUE_TEMPLATE"
GITHUB_YAML: Final = FrozenList((
    ".github/workflows/*",
    ".github/actions/*/action.yml",
    ".github/actions/*/action.yaml",
    "action.yml",
    "action.yaml",
))
YAML_ADVICE: Final = (
    "is YAML; fix: rewrite it as TOML, or, if its tool reads only YAML, a"
    f" `{YAML_CONFIG}` exception with its reason"
)


def yaml_files(files: Iterable[File]) -> OrderedSet[PurePosixPath]:
    paths = FrozenList(file.path for file in files)
    configs = FrozenOrderedSet(
        path.parent for path in paths if path.name in ast_grep.CONFIGS
    )
    return FrozenOrderedSet(
        path
        for path in paths
        if is_config_yaml(path) and configs.isdisjoint(path.parents)
    )


def is_config_yaml(path: PurePosixPath) -> bool:
    return (
        path.suffix in YAML_SUFFIXES
        and path.parent != ISSUE_TEMPLATES
        and not any(fnmatchcase(path.as_posix(), glob) for glob in GITHUB_YAML)
    )


def stale(
    exceptions: Exceptions,
    *,
    rule: str,
    paths: OrderedSet[PurePosixPath],
) -> FrozenList[Issue]:
    return FrozenList(
        stale_exceptions(
            exceptions.entries,
            found=FrozenList(
                Finding(path=path, rule=rule, item=UNNAMED) for path in paths
            ),
            rule=rule,
        )
    )


@final
@record
class Flagged:
    staged: FrozenOrderedSet[PurePosixPath]
    unstaged: FrozenOrderedSet[PurePosixPath]
    shells: FrozenOrderedSet[PurePosixPath]
    yamls: FrozenOrderedSet[PurePosixPath]


def flagged(modes: Modes) -> Flagged:
    tracked = FrozenOrderedSet(file.path for file in modes.index)
    return Flagged(
        staged=FrozenOrderedSet(violations(modes.index, scripts=modes.scripts)),
        unstaged=violations(modes.worktree, scripts=modes.worktree_scripts)
        & tracked,
        shells=FrozenOrderedSet(
            shell_scripts(modes.index, shebangs=modes.shebangs)
        ),
        yamls=FrozenOrderedSet(yaml_files(modes.index)),
    )


def checked(modes: Modes, *, exceptions: Exceptions) -> Outcome:
    found = flagged(modes)
    staged, unstaged = found.staged, found.unstaged
    shells, yamls = found.shells, found.yamls
    return reported(
        FrozenList((
            *(
                values.Finding(
                    rule=MODE,
                    message=advice(
                        path,
                        staged=staged,
                        unstaged=unstaged,
                    ),
                    path=path,
                )
                for path in staged | unstaged
                if not exceptions.covers(MODE, path=path, item=UNNAMED)
            ),
            *(
                values.Finding(
                    rule=SHELL_SCRIPT,
                    message=SHELL_ADVICE,
                    path=path,
                )
                for path in shells
                if not exceptions.covers(SHELL_SCRIPT, path=path, item=UNNAMED)
            ),
            *(
                values.Finding(
                    rule=YAML_CONFIG,
                    message=YAML_ADVICE,
                    path=path,
                )
                for path in yamls
                if not exceptions.covers(YAML_CONFIG, path=path, item=UNNAMED)
            ),
        )),
        stale=stale(exceptions, rule=MODE, paths=staged | unstaged)
        + stale(exceptions, rule=SHELL_SCRIPT, paths=shells)
        + stale(exceptions, rule=YAML_CONFIG, paths=yamls),
    )
