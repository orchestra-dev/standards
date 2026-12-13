from dataclasses import replace
from functools import partial
from typing import Final, Protocol
lazy from collections.abc import Mapping, Sequence

from checks.base.exceptions import Exceptions
from checks.languages.judging import exceptions_at, read, ruled, texts
from std.result import Err, Ok, Result
lazy from checks.base.values import Outcome, Verdict
lazy from checks.plan.declaration import Context
lazy from std.schema import Malformed

from standards_python.languages.payloads import decode_pyproject
from standards_python.rules.pyproject import (
    Pyproject,
    load_pyproject,
    skipped_rules,
)

PYPROJECT: Final = "pyproject.toml"

type Sources = Mapping[str, str]


class SourceJudge(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        files: Sequence[str],
    ) -> Result[Outcome, Malformed]: ...


class SourcesJudge(Protocol):
    @staticmethod
    def __call__(sources: Sources, /, *, exceptions: Exceptions) -> Outcome: ...


type Manifest = Result[Pyproject, Malformed] | None


def pyproject_at(root: str) -> Manifest:
    text = read(root, path=PYPROJECT)
    return decode_pyproject(text) if text is not None else None


def pyproject_loaded(root: str) -> Result[Pyproject, Malformed]:
    return load_pyproject(pyproject_at(root))


def declared_exceptions(root: str) -> Result[Exceptions, Malformed]:
    loaded = pyproject_loaded(root)
    if isinstance(loaded, Err):
        return Err(loaded.error)
    return Ok(replace(exceptions_at(root), skipped=skipped_rules(loaded.value)))


def sourced(
    context: Context,
    *,
    files: Sequence[str],
    judge: SourcesJudge,
) -> Result[Outcome, Malformed]:
    root = context.project
    declared = declared_exceptions(root)
    if isinstance(declared, Err):
        return Err(declared.error)
    return Ok(judge(texts(root, paths=files), exceptions=declared.value))


def checked(
    context: Context,
    *,
    check: str,
    judge: SourceJudge,
    files: Sequence[str],
) -> Verdict:
    return ruled(
        context,
        check=check,
        judge=partial(judge, context, files=files),
    )
