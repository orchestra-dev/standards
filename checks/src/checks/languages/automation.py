from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from std.collections import FrozenList, FrozenOrderedDict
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
from checks.plan.units import WHOLE, config_names
from checks.plan.verdicts import FAILED, NOT_STARTED
from checks.rules.repository import workflows
from checks.runtime.process import captured
from checks.runtime.runner import defer, log_of
from checks.runtime.schemas import DECODERS, known
lazy from checks.plan.declaration import Context

WORKFLOWS: Final = FrozenList((
    ".github/workflows/*.yml",
    ".github/workflows/*.yaml",
))


ACTIONS: Final = FrozenList((
    "action.yml",
    "action.yaml",
    ".github/actions/*/action.yml",
    ".github/actions/*/action.yaml",
))


STEP_FILES: Final = WORKFLOWS + ACTIONS


NO_WORKFLOWS: Final = Verdict(
    status=Skipped(reason=Reason(text="no workflows in .github/workflows")),
)


FETCHED: Final[FrozenOrderedDict[str, PinName]] = FrozenOrderedDict.of({
    "actionlint": "ACTIONLINT",
    "shellcheck": "SHELLCHECK",
})


ERRORS_AS_JSON: Final = "{{range $err := .}}{{json $err}}\\n{{end}}"


def fetch(context: Context, *, name: str, pin: PinName) -> Verdict | None:
    pinned = context.pins.version(pin)
    status = captured(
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


def linted(
    context: Context,
    *,
    paths: Iterable[PurePosixPath],
) -> str | Verdict:
    unfetched = next(
        (
            stopped
            for name, pin in FETCHED.items()
            if (stopped := fetch(context, name=name, pin=pin)) is not None
        ),
        None,
    )
    if unfetched is not None:
        return unfetched
    config: Path = context.logs / "actionlint.yaml"
    errors: Path = context.logs / "actionlint.jsonl"
    _ = config.write_bytes(b"")
    status = captured(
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
    found = errors.read_bytes().decode()
    if workflows.actionlint_failed(status, errors=found):
        return FAILED
    return found


def actionlint(context: Context) -> Verdict:
    paths = listed(context.snapshot, globs=WORKFLOWS)
    found = linted(context, paths=paths) if paths else ""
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
        outcome = yield from workflows.run(
            found,
            files=files,
            exceptions=exceptions,
            records=known(
                DECODERS,
                wanted=workflows.wanted(found, files=files),
            ),
        )
        return outcome

    return ruled(context, check="workflows", judge=workflow_outcome)


def workflow(context: Context) -> Check:
    steps = listed(context.snapshot, globs=STEP_FILES)
    return Check(
        name="workflows",
        run=Whole(run=defer(actionlint)) if steps else NO_WORKFLOWS,
        checkers=checkers_of(actionlint),
        tools=FrozenList(FETCHED.values()),
        units=replace(
            WHOLE,
            configs=config_names(".shellcheckrc", "shellcheckrc"),
        ),
    )
