from dataclasses import replace
from functools import cache, partial, wraps
from pathlib import Path, PurePosixPath
from typing import Final, Never, Protocol
lazy from ast import Module
lazy from collections.abc import Callable

import std.effect
import std.result
from checks.base.exceptions import Exceptions
from checks.base.values import Outcome
from checks.languages.judging import (
    exceptions_at,
    judged,
    readable,
    readable_texts,
    told,
)
from librarian.core.python_bindings import (
    FoundModule,
    ModuleSearch,
    UnknownModule,
)
from librarian.core.symbol_kinds import SymbolKinds
from librarian.shell.interfaces.verification import PythonFeatureQuery
from librarian.shell.python_symbols import (
    MissingTypeStubsError,
    source_reader,
    symbol_kinds,
)
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, Scope
from std.result import Err, Ok, Result, Steps, do
from std.schema import Malformed
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context
lazy from librarian.core.python_bindings import ModuleLookup
lazy from librarian.core.symbol_kinds import ReadModule
lazy from std.collections import OrderedSet

from standards_python.languages.payloads import decode_pyproject
from standards_python.rules import cli_main, std_api
from standards_python.rules.pyproject import (
    ProjectRole,
    Pyproject,
    load_pyproject,
    skipped_rules,
)
lazy from standards_python.rules.type_applications import IndexSymbols

PYPROJECT: Final = PurePosixPath("pyproject.toml")

type Sources = OrderedMapping[PurePosixPath, str]


class SourceJudge(Protocol):
    @staticmethod
    def __call__(
        context: Context,
        /,
        *,
        files: OrderedSequence[PurePosixPath],
    ) -> Effect[Outcome, Malformed | MissingTypeStubsError, Scope]: ...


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
    match pyproject_at(root):
        case std.result.Ok(declared):
            return load_pyproject(declared)
        case failure:
            return std.result.Err(failure.error)


def project_role(
    context: Context,
    *,
    part: Pyproject,
) -> Result[ProjectRole | None, Malformed]:
    match context.snapshot:
        case Ok(snapshot) if snapshot.root != context.project:
            root = snapshot.root
        case _:
            return Ok(part.tools.role)
    if part.tools.role is not None:
        return Err(
            Malformed(
                message=f"{context.project}/{PYPROJECT}: declare tool.standards.role in the project root"
            )
        )
    match pyproject_loaded(root):
        case Ok(manifest):
            return Ok(manifest.tools.role)
        case failure:
            return Err(failure.error)


@do
def declared_exceptions(context: Context) -> Steps[Exceptions, Malformed]:
    declared = yield from pyproject_loaded(context.project)
    role = yield from project_role(context, part=declared)
    exceptions = yield from exceptions_at(context.project)
    return replace(exceptions, skipped=skipped_rules(role))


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
    declared = yield from declared_exceptions(context)
    sources = yield from readable_texts(root, paths=files)
    return judge(sources, exceptions=declared)


def api_query(
    context: Context,
    *,
    role: ProjectRole | None,
    requested: OrderedSet[str],
) -> PythonFeatureQuery | None:
    if role == "runtime":
        return None
    match context.snapshot:
        case Ok(snapshot):
            root = snapshot.root.absolute()
        case _:
            root = context.project.absolute()

    def evaluate(read: ReadModule) -> FrozenOrderedSet[str]:
        return FrozenOrderedSet(
            std_api.provided(requested, root=root, read=read)
        )

    return PythonFeatureQuery(key=repr((root, requested)), evaluate=evaluate)


def available(
    context: Context,
    *,
    role: ProjectRole | None,
    requested: OrderedSet[str],
) -> FrozenOrderedSet[str]:
    query = api_query(context, role=role, requested=requested)
    if query is None:
        return std_api.MISSING
    project = context.project.absolute()
    read = cache(source_reader(project))
    return FrozenOrderedSet(query.evaluate(read))


def stub_overlay(name: str, *, read: ReadModule) -> ModuleLookup | None:
    if not name.startswith("google.protobuf.") or not name.endswith("_pb2"):
        return None
    generated = read(name)
    source = generated.source
    if source is None or source.file.suffix != ".py":
        return generated
    namespace = source.file.parent.parent
    if namespace.name != "google":
        return generated
    expected = (
        namespace.with_name("google-stubs")
        / "protobuf"
        / f"{source.file.stem}.pyi"
    )
    stub = read(name.replace("google.", "google-stubs.", 1))
    search = ModuleSearch(
        roots=FrozenList((*generated.search.roots, *stub.search.roots)),
        candidates=FrozenList((
            *generated.search.candidates,
            *stub.search.candidates,
        )),
        providers=FrozenList((
            *generated.search.providers,
            *stub.search.providers,
        )),
    )
    selected = (
        replace(stub.source, module=source.module)
        if stub.source is not None and stub.source.file == expected
        else source
    )
    match generated, stub:
        case (UnknownModule() as failure, _) | (_, UnknownModule() as failure):
            return replace(failure, search=search, source=selected)
        case _:
            return FoundModule(search=search, source=selected)


def source_with_stubs(name: str, *, read: ReadModule) -> ModuleLookup:
    return stub_overlay(name, read=read) or read(name)


def project_index(root: Path) -> IndexSymbols:
    absolute = root.absolute()
    modules = cache(source_reader(absolute))
    read = partial(source_with_stubs, read=modules)

    def index(tree: Module, path: PurePosixPath) -> SymbolKinds:
        return symbol_kinds(
            tree, file=absolute / path, root=absolute, read=read
        )

    return index


def indexed(tree: Module, path: PurePosixPath, *, root: Path) -> SymbolKinds:
    return project_index(root)(tree, path)


def judge_sources[T, **P](
    judge: Callable[P, Result[T, Malformed]],
) -> Callable[P, Effect[T, Malformed | MissingTypeStubsError]]:
    @wraps(judge)
    def pending(
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> Effect[T, Malformed | MissingTypeStubsError]:
        inspect_source = partial(judge, *args, **kwargs)
        return blocking.call(
            std.result.catching(MissingTypeStubsError)(inspect_source)
        )

    return pending


@std.effect.do
def checked(
    context: Context,
    *,
    check: str,
    judge: SourceJudge,
    files: OrderedSequence[PurePosixPath],
) -> std.effect.Steps[Verdict, Never, Scope]:
    match (yield from judge(context, files=files).merged()):
        case MissingTypeStubsError() as error:
            unavailable = Outcome(
                status=1,
                lines=FrozenList((
                    f"{check} in {context.project}: {error}; fix: reinstall the pinned typeshed-client package in the checks environment",
                )),
            )
            result = yield from blocking.call(
                partial(told, context, check=check, outcome=unavailable)
            )
            return result
        case Malformed() as error:
            outcome: Result[Outcome, Malformed] = Err(error)
        case found:
            outcome = Ok(found)
    verdict = yield from blocking.call(
        partial(judged, context, check=check, result=outcome)
    )
    return verdict
