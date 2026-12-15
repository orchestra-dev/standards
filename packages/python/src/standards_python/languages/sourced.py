from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Final, Protocol
lazy from ast import Module

from checks.base.exceptions import Exceptions
from checks.base.values import Outcome
from checks.languages.judging import exceptions_at, read, ruled, texts, told
from librarian.shell.infrastructure.python_sources import MissingTypeStubsError
from librarian.shell.python_symbols import symbol_kinds
from std.collections import FrozenList, ReadableMapping, ReadableSequence
from std.result import Err, Ok, Result, catching
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.schema import Malformed

from standards_python.languages.payloads import decode_pyproject
from standards_python.rules import cli_main
from standards_python.rules.pyproject import (
    Pyproject,
    load_pyproject,
    skipped_rules,
)

PYPROJECT: Final = "pyproject.toml"

type Sources = ReadableMapping[str, str]


class SourceJudge(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        files: ReadableSequence[str],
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


def cli_main_judged(
    context: Context,
    *,
    files: ReadableSequence[str],
) -> Result[Outcome, Malformed]:
    declared = pyproject_loaded(context.project)
    if isinstance(declared, Err):
        return Err(declared.error)
    return Ok(
        cli_main.run(
            declared.value,
            sources=texts(context.project, paths=files),
            exceptions=exceptions_at(context.project),
        ),
    )


def sourced(
    context: Context,
    *,
    files: ReadableSequence[str],
    judge: SourcesJudge,
) -> Result[Outcome, Malformed]:
    root = context.project
    declared = declared_exceptions(root)
    if isinstance(declared, Err):
        return Err(declared.error)
    return Ok(judge(texts(root, paths=files), exceptions=declared.value))


def indexed(tree: Module, path: str, *, root: Path) -> SymbolKinds:
    return symbol_kinds(tree, file=Path(path), root=root)


@catching(MissingTypeStubsError)
def judge_sources(
    context: Context,
    *,
    check: str,
    judge: SourceJudge,
    files: ReadableSequence[str],
) -> Verdict:
    return ruled(
        context,
        check=check,
        judge=partial(judge, context, files=files),
    )


def checked(
    context: Context,
    *,
    check: str,
    judge: SourceJudge,
    files: ReadableSequence[str],
) -> Verdict:
    result = judge_sources(context, check=check, judge=judge, files=files)
    if isinstance(result, Err):
        error = result.error
        return told(
            context,
            check=check,
            outcome=Outcome(
                status=1,
                lines=FrozenList((
                    f"{check} in {context.project}: {error}; fix: reinstall the pinned typeshed-client package in the checks environment",
                )),
            ),
        )
    return result.value
