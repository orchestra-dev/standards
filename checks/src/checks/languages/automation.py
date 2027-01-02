from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Never
lazy from collections.abc import Iterable

import std.effect
from std import blocking
from std.collections import FrozenList, FrozenOrderedDict
from std.files import File
from std.record import amend, to
from std.result import Steps, do
from std.schema import Malformed

from checks.base.git_index import listed
from checks.base.pins import PinName
from checks.base.values import Failed, Outcome, Reason, Skipped, Verdict
from checks.languages.judging import (
    checkers_of,
    exceptions_at,
    readable_texts,
    ruled,
)
from checks.languages.tools import NO_UVX
from checks.plan.declaration import Check, Whole
from checks.plan.units import WHOLE, Units, config_names
from checks.plan.verdicts import FAILED, NOT_STARTED
from checks.rules.repository import workflows
from checks.runtime.process import captured, kept
from checks.runtime.runner import log_of
from checks.runtime.schemas import DECODERS, known
lazy from checks.plan.declaration import Context

WORKFLOWS: Final = FrozenList(
    ".github/workflows/*.yml", ".github/workflows/*.yaml"
)


ACTIONS: Final = FrozenList(
    "action.yml",
    "action.yaml",
    ".github/actions/*/action.yml",
    ".github/actions/*/action.yaml",
)


STEP_FILES: Final = WORKFLOWS + ACTIONS


NO_WORKFLOWS: Final = Verdict(
    status=Skipped(reason=Reason(text="no workflows in .github/workflows")),
)


FETCHED: Final[FrozenOrderedDict[str, PinName]] = FrozenOrderedDict.of({
    "actionlint": "ACTIONLINT",
    "shellcheck": "SHELLCHECK",
})


ERRORS_AS_JSON: Final = "{{range $err := .}}{{json $err}}\\n{{end}}"


@std.effect.do
def fetch(
    context: Context,
    *,
    name: str,
    pin: PinName,
) -> std.effect.Steps[Verdict | None, Never]:
    pinned = context.pins.version(pin)
    status = yield from captured(
        context,
        argv=("uvx", "-q", "--from", f"{name}-py=={pinned}", name, "--version"),
        output=context.logs / f"{name}.version",
        log=log_of(context, name="workflows"),
    )
    source = f"https://pypi.org/project/{name}-py/{pinned}/"
    if status == NOT_STARTED:
        return NO_UVX
    if status:
        return Verdict(
            status=Failed(
                reason=Reason(
                    text=f"{name} {pinned} not fetched from {source}",
                ),
            ),
        )
    return None


@std.effect.do
def linted(
    context: Context,
    *,
    paths: Iterable[PurePosixPath],
) -> std.effect.Steps[str | Verdict, Never]:
    for name, pin in FETCHED.items():
        if (
            failure := (yield from fetch(context, name=name, pin=pin))
        ) is not None:
            return failure
    config: Path = context.logs / "actionlint.yaml"
    errors: Path = context.logs / "actionlint.jsonl"
    yield from kept(File(config), text=b"")
    status = yield from captured(
        context,
        argv=(
            "uvx",
            "-q",
            "--from",
            f"actionlint-py=={context.pins.ACTIONLINT}",
            "--with",
            f"shellcheck-py=={context.pins.SHELLCHECK}",
            "actionlint",
            "-config-file",
            config.as_posix(),
            "-shellcheck=shellcheck",
            "-pyflakes=",
            "-format",
            ERRORS_AS_JSON,
            *map(str, paths),
        ),
        output=errors,
        log=log_of(context, name="workflows"),
    )
    data = yield from blocking.call(errors.read_bytes)
    found = data.decode()
    if workflows.actionlint_failed(status, errors=found):
        return FAILED
    return found


@std.effect.do
def actionlint(context: Context) -> std.effect.Steps[Verdict, Never]:
    paths = listed(context.snapshot, globs=WORKFLOWS)
    found = (yield from linted(context, paths=paths)) if paths else ""
    match found:
        case Verdict():
            return found
        case _:
            pass

    @do
    def workflow_outcome() -> Steps[Outcome, Malformed]:
        files = yield from readable_texts(
            context.project,
            paths=listed(context.snapshot, globs=STEP_FILES),
        )
        exceptions = yield from exceptions_at(context.project)
        required = workflows.wanted(found, files=files)
        outcome = yield from workflows.run(
            found,
            files=files,
            exceptions=exceptions,
            records=known(DECODERS, wanted=required),
        )
        return outcome

    verdict = yield from blocking.call(
        partial(ruled, context, check="workflows", judge=workflow_outcome)
    )
    return verdict


def workflow(context: Context) -> Check:
    steps = listed(context.snapshot, globs=STEP_FILES)
    return Check(
        name="workflows",
        run=Whole(run=actionlint) if steps else NO_WORKFLOWS,
        checkers=checkers_of(actionlint),
        tools=FrozenList.of(FETCHED.values()),
        units=amend(
            WHOLE,
            to(
                Units,
                configs=config_names(".shellcheckrc", "shellcheckrc"),
            ),
        ),
    )
