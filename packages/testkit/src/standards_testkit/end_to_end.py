import os
from os import defpath
from pathlib import Path
from sys import executable
from typing import final

from checks.base.schema import EMPTY_MAPPING
from checks.plan import command_checks
from checks.plan.declaration import Command
from checks.runtime.process import SUBPROCESSES, logged
from checks.runtime.stream import CheckLine
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record
lazy from checks.base.collections import ReadableMapping

from standards_testkit.helpers import decode_json, git_environment


@final
@record
class PartRun:
    status: int
    checks: FrozenList[CheckLine]
    output: str

    def outcome(self, check: str) -> FrozenList[str]:
        return FrozenList(
            result.status for result in self.checks if result.check == check
        )

    def log(self, check: str) -> str:
        (result,) = (found for found in self.checks if found.check == check)
        log = result.logged.log if result.logged else ""
        return Path(log).read_text(encoding="utf-8")


def run_part(
    language: str,
    *checks: str,
    project: Path,
    mode: str = "run",
    environment: ReadableMapping[str, str] | None = None,
) -> PartRun:
    named = ", ".join(f'"{check}"' for check in checks)
    declared = f'language = "{language}"\npath = "{project.name}"\n'
    _ = (project.parent / command_checks.CHECKS_TOML).write_text(
        f"[[part]]\n{declared}checks = [{named}]\n",
        encoding="utf-8",
    )
    output = project.parent / f"{project.name}.out"
    status = logged(
        SUBPROCESSES,
        command=Command(
            argv=FrozenList((executable, "-m", "checks", mode)),
            env=FrozenOrderedDict.of({
                **os.environ,
                **git_environment(os.environ.get("PATH", defpath)),
                **(environment or EMPTY_MAPPING),
            }),
            cwd=str(project.parent),
        ),
        log=str(output),
    )
    text = output.read_text(encoding="utf-8")
    return PartRun(
        status=status,
        checks=FrozenList(
            decode_json(line, schema=CheckLine)
            for line in text.splitlines()
            if line.endswith('"record":"check"}')
        ),
        output=text,
    )
