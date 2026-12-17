from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final, Protocol
lazy from ast import Module

from checks.base.exceptions import Exceptions
from checks.base.values import Outcome
from checks.languages.judging import (
    exceptions_at,
    readable,
    readable_texts,
    ruled,
    told,
)
from librarian.shell.infrastructure.python_sources import MissingTypeStubsError
from librarian.shell.python_symbols import symbol_kinds
from std.collections import (
    FrozenList,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Result, Steps, catching, do, value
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

PYPROJECT: Final = PurePosixPath("pyproject.toml")

type Sources = OrderedMapping[PurePosixPath, str]


class SourceJudge(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        files: OrderedSequence[PurePosixPath],
    ) -> Result[Outcome, Malformed]: ...


class SourcesJudge(Protocol):
    @staticmethod
    def __call__(sources: Sources, /, *, exceptions: Exceptions) -> Outcome: ...


type Manifest = Result[Pyproject, Malformed] | None


@do
def pyproject_at(root: Path) -> Steps[Manifest, Malformed]:
    match (yield from readable(root, path=PYPROJECT)):
        case None:
            return None
        case contents:
            return decode_pyproject(contents)


def pyproject_loaded(root: Path) -> Result[Pyproject, Malformed]:
    return pyproject_at(root) >> load_pyproject


@do
def declared_exceptions(root: Path) -> Steps[Exceptions, Malformed]:
    declared = yield from pyproject_loaded(root)
    exceptions = yield from exceptions_at(root)
    return replace(exceptions, skipped=skipped_rules(declared))


@do
def cli_main_judged(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
) -> Steps[Outcome, Malformed]:
    root = context.project
    declared = yield from pyproject_loaded(root)
    sources = yield from readable_texts(root, paths=files)
    exceptions = yield from exceptions_at(root)
    return cli_main.run(declared, sources=sources, exceptions=exceptions)


@do
def sourced(
    context: Context,
    *,
    files: OrderedSequence[PurePosixPath],
    judge: SourcesJudge,
) -> Steps[Outcome, Malformed]:
    root = context.project
    declared = yield from declared_exceptions(root)
    sources = yield from readable_texts(root, paths=files)
    return judge(sources, exceptions=declared)


def indexed(tree: Module, path: PurePosixPath, *, root: Path) -> SymbolKinds:
    return symbol_kinds(tree, file=Path(path), root=root)


@catching(MissingTypeStubsError)
def judge_sources(
    context: Context,
    *,
    check: str,
    judge: SourceJudge,
    files: OrderedSequence[PurePosixPath],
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
    files: OrderedSequence[PurePosixPath],
) -> Verdict:
    def unavailable(error: MissingTypeStubsError) -> Verdict:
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

    return value(
        judge_sources(context, check=check, judge=judge, files=files)
        | unavailable
    )
