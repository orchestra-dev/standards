from pathlib import Path
from typing import final

from std.collections import FrozenList
from std.record import record

from checks.plan.command_checks import CHECKS_TOML, load, nameable
from checks.plan.declaration import Context
from checks.plan.selection import Project
from checks.runtime.git import untracked, worktree
from checks.runtime.schemas import decode_checks
lazy from checks.plan.declaration import Check
lazy from checks.runtime.package import Run


@final
@record
class Declared:
    toolchain: str
    checks: FrozenList[Check]


def read(folder: str, *, name: str) -> str | None:
    path = Path(folder, name)
    if not path.is_file():
        return None
    return path.read_bytes().decode().replace("\r\n", "\n")


def context_of(run: Run) -> Context:
    return Context(
        project=run.project,
        standards=run.home,
        pins=run.pins,
        snapshot=worktree(run.project),
        logs=run.logs,
        tools=run.tools,
        environment=run.environment,
        languages=run.languages,
    )


def declared(run: Run, *, context: Context) -> Declared:
    return Declared(
        toolchain=run.package.toolchain(context),
        checks=run.package.checks(context),
    )


def project_of(run: Run, *, context: Context) -> Project:
    language = run.package.language
    members = run.package.packages(context)
    declared_checks = (
        None
        if untracked(run.project, name=CHECKS_TOML)
        else read(run.project, name=CHECKS_TOML)
    )
    return Project(
        language=language,
        members=members,
        command_checks=load(
            decode_checks(declared_checks)
            if declared_checks is not None
            else None,
            language=language,
            packages=nameable(
                members,
                named=run.package.command_check_packages,
            ),
        ),
        context=context,
    )
