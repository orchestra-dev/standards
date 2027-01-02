import os
from os import defpath
from pathlib import Path
from sys import executable
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

from checks.base.schema import EMPTY_MAPPING
from checks.plan import command_checks
from checks.plan.declaration import Command
from checks.plan.stream import CheckLine
from checks.runtime.adapters import completed
from checks.runtime.process import SUBPROCESSES, logged
from librarian.shell.outcome_scope import OUTCOME_REVISION, OUTCOME_SCOPE
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.record import record

from standards_testkit.helpers import decode_json, git_environment
from standards_testkit.worktrees import commit_index, held, track

MANIFEST_WIDTH: Final = 100
OUTER_CHECKOUT: Final = FrozenOrderedSet(
    OUTCOME_SCOPE,
    OUTCOME_REVISION,
    "GITHUB_ACTIONS",
    "GITHUB_EVENT_NAME",
    "GITHUB_EVENT_PATH",
    "GITHUB_SHA",
)


def fixture_environment(
    inherited: OrderedMapping[str, str],
) -> OrderedMapping[str, str]:
    return FrozenOrderedDict.of_pairs(
        (name, value)
        for name, value in inherited.items()
        if name not in OUTER_CHECKOUT
    )


@final
@record
class PartRun:
    status: int
    checks: FrozenList[CheckLine]
    output: str

    def outcome(self, check: str) -> Iterator[str]:
        return (
            result.status for result in self.checks if result.check == check
        )

    def log(self, check: str) -> str:
        [result] = (found for found in self.checks if found.check == check)
        log = result.logged.log if result.logged else ""
        return Path(log).read_text(encoding="utf-8")


def part_declaration(language: str, *, checks: Iterable[str]) -> str:
    names = FrozenList.of(f'"{check}"' for check in checks)
    inline = f"checks = [{', '.join(names)}]"
    if len(inline) > MANIFEST_WIDTH:
        entries = "".join(f"  {name},\n" for name in names)
        line = f"checks = [\n{entries}]"
    else:
        line = inline
    return f'[[part]]\nlanguage = "{language}"\npath = "."\n{line}\n'


def run_part(
    language: str,
    *checks: str,
    project: Path,
    mode: str = "run",
    environment: OrderedMapping[str, str] | None = None,
) -> PartRun:
    manifest = project / command_checks.CHECKS_TOML
    declaration = part_declaration(language, checks=checks)
    if held(manifest) != declaration:
        _ = manifest.write_text(declaration, encoding="utf-8")
        track(manifest)
        _ = commit_index(project)
    output = project.parent / f"{project.name}.out"
    work = logged(
        SUBPROCESSES,
        command=Command(
            argv=FrozenList(executable, "-m", "checks", mode),
            env=FrozenOrderedDict.of({
                **fixture_environment(FrozenOrderedDict.of(os.environ)),
                **git_environment(os.environ.get("PATH", defpath)),
                **(environment or EMPTY_MAPPING),
            }),
            cwd=str(project),
        ),
        log=output,
    )
    status = completed(work)
    text = output.read_text(encoding="utf-8")
    return PartRun(
        status=status,
        checks=FrozenList.of(
            decode_json(line, schema=CheckLine)
            for line in text.splitlines()
            if line.endswith('"record":"check"}')
        ),
        output=text,
    )
