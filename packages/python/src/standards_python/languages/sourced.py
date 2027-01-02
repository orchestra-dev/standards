from functools import cache, partial, wraps
from pathlib import Path, PurePosixPath
from typing import Final, Never, Protocol, assert_never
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
    MissingModule,
    ModuleSource,
    UnknownModule,
)
from librarian.core.symbol_kinds import SymbolKinds
from librarian.shell.python_symbols import (
    MissingTypeStubsError,
    source_reader,
    symbol_kinds,
)
from std import blocking
from std.codec import Toml
from std.collections import (
    FrozenList,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.effect import Effect, Scope
from std.record import amend, to
from std.result import Err, Ok, Result, Steps, do
from std.schema import Malformed
lazy from checks.base.values import Verdict
lazy from checks.plan.declaration import Context
lazy from librarian.core.python_bindings import ModuleLookup
lazy from librarian.core.symbol_kinds import ReadModule
lazy from std.collections import OrderedSet

from standards_python.languages.payloads import decode_pyproject
from standards_python.rules import cli_main, std_api
from standards_python.rules.outside_users import USED_BY, UsedBy
from standards_python.rules.pyproject import (
    ProjectRole,
    Pyproject,
    load_pyproject,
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


pyproject_read: Final = blocking.step(pyproject_loaded)


def unread_users(error: Malformed) -> Malformed:
    return error.at(USED_BY.as_posix())


@do
def used_by_at(root: Path) -> Steps[UsedBy | None, Malformed]:
    match (yield from readable(root, path=USED_BY)):
        case None:
            return None
        case contents:
            used_by = yield from (
                Toml(UsedBy).parse(contents).failing_as(unread_users)
            )
            return used_by


used_by_read: Final = blocking.step(used_by_at)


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
    declared = yield from exceptions_at(context.project)
    sources = yield from readable_texts(root, paths=files)
    return judge(sources, exceptions=declared)


def available(
    context: Context,
    *,
    role: ProjectRole | None,
    requested: OrderedSet[str],
) -> FrozenOrderedSet[str]:
    if role == "runtime":
        return std_api.MISSING
    match context.snapshot:
        case Ok(snapshot):
            root = snapshot.root.absolute()
        case _:
            root = context.project.absolute()
    project = context.project.absolute()
    read = cache(source_reader(project))
    return FrozenOrderedSet.of(
        std_api.provided(requested, root=root, read=read)
    )


def source_with_stubs(name: str, *, read: ReadModule) -> ModuleLookup:
    lookup = read(name)
    source = lookup.source
    if (
        source is None
        or not name.startswith("google.protobuf.")
        or not name.endswith("_pb2")
        or source.file.suffix != ".py"
    ):
        return lookup
    namespace = source.file.parent.parent
    if namespace.name != "google":
        return lookup
    expected = (
        namespace.with_name("google-stubs")
        / "protobuf"
        / f"{source.file.stem}.pyi"
    )
    match read(name.replace("google.", "google-stubs.", 1)):
        case MissingModule():
            return lookup
        case stub if stub.source is not None and stub.source.file == expected:
            aliased = amend(stub.source, to(ModuleSource, module=source.module))
            match stub:
                case FoundModule():
                    return amend(stub, to(FoundModule, source=aliased))
                case UnknownModule():
                    return amend(stub, to(UnknownModule, source=aliased))
                case _:
                    assert_never(stub)
        case _:
            return lookup


def project_index(root: Path) -> IndexSymbols:
    absolute = root.absolute()
    modules = source_reader(absolute)
    read = cache(partial(source_with_stubs, read=modules))

    def index(tree: Module, path: PurePosixPath) -> SymbolKinds:
        return symbol_kinds(
            tree, file=absolute / path, root=absolute, read=read
        )

    return index


def indexed(tree: Module, path: PurePosixPath, *, root: Path) -> SymbolKinds:
    return project_index(root)(tree, path)


def judge_sources[**P](
    judge: Callable[P, Result[Outcome, Malformed]],
) -> Callable[P, Effect[Outcome, Malformed | MissingTypeStubsError]]:
    @wraps(judge)
    def pending(
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> Effect[Outcome, Malformed | MissingTypeStubsError]:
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
                lines=FrozenList(
                    f"{check} in {context.project}: {error}; fix: reinstall the pinned typeshed-client package in the checks environment"
                ),
            )
            result = yield from (
                context >> told(check=check, outcome=unavailable)
            )
            return result
        case Malformed() as error:
            outcome: Result[Outcome, Malformed] = Err(error)
        case found:
            outcome = Ok(found)
    verdict = yield from (context >> judged(check=check, result=outcome))
    return verdict
