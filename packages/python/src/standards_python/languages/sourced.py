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
from std.collections import FrozenList, OrderedMapping, OrderedSequence
from std.result import Result, catching, value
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

type Sources = OrderedMapping[str, str]


class SourceJudge(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        files: OrderedSequence[str],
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
    def excepted(declared: Pyproject) -> Exceptions:
        return replace(exceptions_at(root), skipped=skipped_rules(declared))

    return pyproject_loaded(root) >> excepted


def cli_main_judged(
    context: Context,
    *,
    files: OrderedSequence[str],
) -> Result[Outcome, Malformed]:
    def judged(declared: Pyproject) -> Outcome:
        return cli_main.run(
            declared,
            sources=texts(context.project, paths=files),
            exceptions=exceptions_at(context.project),
        )

    return pyproject_loaded(context.project) >> judged


def sourced(
    context: Context,
    *,
    files: OrderedSequence[str],
    judge: SourcesJudge,
) -> Result[Outcome, Malformed]:
    root = context.project

    def judged(declared: Exceptions) -> Outcome:
        return judge(texts(root, paths=files), exceptions=declared)

    return declared_exceptions(root) >> judged


def indexed(tree: Module, path: str, *, root: Path) -> SymbolKinds:
    return symbol_kinds(tree, file=Path(path), root=root)


@catching(MissingTypeStubsError)
def judge_sources(
    context: Context,
    *,
    check: str,
    judge: SourceJudge,
    files: OrderedSequence[str],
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
    files: OrderedSequence[str],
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
