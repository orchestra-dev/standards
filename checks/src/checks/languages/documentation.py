from functools import cache, partial
from json import dumps
from pathlib import Path, PurePosixPath
from typing import Never, Protocol, final
lazy from collections.abc import Iterable

import std.effect
import std.files
from librarian.core.digests import content_digest
from librarian.core.keys import Key
from librarian.core.python_bindings import (
    FoundModule,
    MissingModule,
    ModuleName,
    ModuleSearch,
    ModuleSource,
)
from std import blocking
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.effect import Effect
from std.record import error, record
from std.result import (
    Err,
    Ok,
    Result,
    Steps,
    catching,
    collected,
    do,
    raised,
)
from std.schema import Malformed
from std.stream import step
lazy from librarian.core.python_bindings import ModuleLookup

from checks.base.imports import parsed_module
from checks.base.values import Outcome, Verdict, summarized
from checks.languages import architecture
from checks.languages.checkout import scoped, unworked, worktree_step
from checks.languages.judging import (
    checkers_of,
    judged,
    readable,
    readable_texts,
    texts_read,
)
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Check
from checks.plan.parts import PartsFile
from checks.plan.units import WHOLE, PartScope, ProjectedPart, Units
from checks.rules.docs import doc_links, glossary, symbols
from checks.rules.docs.doc_links import scope_of
from checks.rules.repository import generated, markdown
from checks.rules.repository.markdown import Specs
from checks.runtime.git import worktree
from checks.runtime.schemas import decode_parts
lazy from checks.base.git_index import GitFailure, Snapshot
lazy from checks.plan.declaration import Context
lazy from checks.rules.docs.doc_links import Scope


@blocking.step
@do
def markdown_paths_at(folder: Path) -> Steps[PartsFile, Malformed]:
    text = yield from readable(folder, path=CHECKS_TOML)
    match decode_parts(text) if text is not None else None:
        case Ok(found):
            return found
        case _:
            return PartsFile()


@final
@error
class SymbolIndexError(Exception):
    message: str


@final
@record
class Links:
    texts: FrozenOrderedDict[PurePosixPath, str]
    references: FrozenList[symbols.Reference]


def python_module(
    root: Path,
    *,
    name: str,
    path: PurePosixPath,
) -> ModuleSource:
    match readable(root, path=path):
        case Err(problem):
            raise SymbolIndexError(message=problem.message)
        case Ok(str() as contents):
            parsed = parsed_module(contents, filename=path.as_posix())
            return ModuleSource(
                module=ModuleName(name),
                file=path,
                tree=raised(parsed),
            )
        case _:
            raise SymbolIndexError(message=f"{path} is missing")


@catching(SymbolIndexError, SyntaxError, OSError)
def referenced(
    root: Path,
    *,
    scope: Scope,
    sources: OrderedMapping[PurePosixPath, str],
) -> FrozenList[symbols.Reference]:
    paths = symbols.modules(scope)

    @cache
    def read(name: str) -> ModuleLookup:
        match paths.get(name):
            case None:
                return MissingModule(search=ModuleSearch())
            case [path]:
                return FoundModule(
                    source=python_module(root, name=name, path=path),
                    search=ModuleSearch(candidates=FrozenList((path,))),
                )
            case choices:
                paths_found = ", ".join(map(str, choices))
                raise SymbolIndexError(
                    message=f"ambiguous module {name} in {paths_found}"
                )

    roots = symbols.namespaces(paths)
    return FrozenList(
        symbols.references(scope, texts=sources, roots=roots, read=read)
    )


def unavailable(problem: SymbolIndexError | SyntaxError | OSError) -> Malformed:
    match problem:
        case SymbolIndexError():
            detail = problem.message
        case SyntaxError():
            detail = f"{problem.filename}:{problem.lineno}: {problem.msg}"
        case _:
            detail = str(problem)
    return Malformed(
        message=f"Python symbol index unavailable: {detail}; fix: restore the referenced module"
    )


@blocking.step
@do
def link_texts(
    root: Path,
    *,
    scope: Scope,
) -> Steps[Links, Malformed]:
    sources = yield from readable_texts(root, paths=scope.sources)
    targets = yield from readable_texts(
        root, paths=doc_links.targets(scope, sources=sources)
    )
    references = yield from referenced(
        root, scope=scope, sources=sources
    ).failing_as(unavailable)
    return Links(texts=sources | targets, references=references)


@step
def link_findings(links: Links, *, scope: Scope) -> Outcome:
    return summarized(
        doc_links.findings(scope, texts=links.texts)
        + FrozenList(symbols.findings(links.references)),
    )


def linked(root: Path, *, scope: Scope) -> Effect[Outcome, Malformed]:
    return root >> link_texts(scope=scope) >> link_findings(scope=scope)


@std.effect.do
def generated_bodies(
    folder: Path,
    *,
    texts: Iterable[str],
) -> std.effect.Steps[FrozenOrderedDict[str, str], Malformed]:
    if not any(
        generated.uses(text, name=generated.ARCHITECTURE) for text in texts
    ):
        return FrozenOrderedDict()
    body = yield from architecture.diagram(folder)
    return FrozenOrderedDict.of({generated.ARCHITECTURE: body})


@final
@record
class Documents:
    specs: Specs | None
    fixtures: FrozenList[PurePosixPath]
    texts: FrozenOrderedDict[PurePosixPath, str]
    generated: FrozenOrderedDict[str, str]


@std.effect.do
def documents(
    root: Path,
    *,
    scope: Scope,
) -> std.effect.Steps[Documents, Malformed]:
    allowed = yield from (root >> markdown_paths_at)
    specs = allowed.specs if isinstance(allowed.specs, Specs) else None
    fixtures = allowed.fixtures or FrozenList()
    paths = (
        path
        for path in scope.sources
        if markdown.judged(path, specs=specs, fixtures=fixtures)
    )
    texts = yield from (root >> texts_read(paths=paths))
    bodies = yield from generated_bodies(
        root / scope.prefix, texts=texts.values()
    )
    return Documents(
        specs=specs, fixtures=fixtures, texts=texts, generated=bodies
    )


@std.effect.do
def budgeted(
    root: Path,
    *,
    scope: Scope,
) -> std.effect.Steps[Outcome, Malformed]:
    source = yield from documents(root, scope=scope)
    return markdown.budgeted(
        source.texts,
        prefix=scope.prefix,
        specs=None,
        generated=source.generated,
    )


@step
@do
def rewritten_file(
    path: PurePosixPath,
    *,
    text: str,
    name: str,
    body: str,
) -> Steps[tuple[PurePosixPath, str], Malformed]:
    def invalid(issue: str) -> Malformed:
        return Malformed(message=f"{path}: {issue}")

    wanted = yield from generated.rewrite(
        text, name=name, body=body
    ).failing_as(invalid)
    return path, wanted


def unreadable_repository(failure: GitFailure) -> Malformed:
    return Malformed(message=failure.message)


@std.effect.do
def generate(
    folder: Path,
    *,
    name: str,
) -> std.effect.Steps[FrozenList[str], Malformed]:
    taken = yield from blocking.call(partial(worktree, folder)).failing_as(
        unreadable_repository
    )
    scope = scope_of(
        (
            entry.path
            for entry in taken.worktree
            if entry.mode in {"100644", "100755"}
        ),
        prefix=PurePosixPath(taken.prefix),
    )
    source = yield from documents(taken.root, scope=scope)
    body = source.generated.get(name, "")
    changed = yield from collected(
        path >> rewritten_file(text=text, name=name, body=body)
        for path, text in source.texts.items()
    )
    files = FrozenOrderedDict(
        (path, text) for path, text in changed if text != source.texts.get(path)
    )
    written = yield from write_generated(taken.root, files=files)
    return written


@std.effect.do
def write_generated(
    folder: Path,
    *,
    files: OrderedMapping[PurePosixPath, str],
) -> std.effect.Steps[FrozenList[str], Malformed]:
    for path, text in files.items():
        match (
            yield from (
                text.encode()
                >> std.files.write(bytes, mode="replace")
                >> folder / path
            ).merged()
        ):
            case OSError() as error:
                yield from Err(Malformed(message=f"{path}: {error}"))
            case _:
                pass
    return FrozenList(str(path) for path in files)


def glossary_texts(
    root: Path,
    *,
    paths: Iterable[PurePosixPath],
) -> Effect[FrozenOrderedDict[PurePosixPath, str], Malformed]:
    return root >> texts_read(paths=paths)


def defined(
    root: Path,
    *,
    scope: Scope,
) -> Effect[Outcome, Malformed]:
    def judge(texts: OrderedMapping[PurePosixPath, str]) -> Outcome:
        return glossary.run(scope, texts=texts)

    return glossary_texts(root, paths=glossary.documents(scope)) >> judge


class DocumentStep[T](Protocol):
    @staticmethod
    def __call__(root: Path, /, *, scope: Scope) -> Effect[T, Malformed]: ...


@std.effect.do
def scope_judged[T](
    judge: DocumentStep[T],
    *,
    context: Context,
    taken: Snapshot,
) -> std.effect.Steps[T, Malformed]:
    scope = yield from blocking.call(partial(scoped, context, taken=taken))
    result = yield from judge(taken.root, scope=scope)
    return result


@std.effect.effect
async def documented(
    context: Context,
    *,
    check: str,
    judge: DocumentStep[Outcome],
) -> Result[Verdict, Never]:
    match context.snapshot:
        case Err(error):
            return Ok(unworked(error))
        case returned:
            taken = returned.value
    result = await scope_judged(judge, context=context, taken=taken)
    return await blocking.call(
        partial(judged, context, check=check, result=result)
    )


def documents_digest(
    scope: Scope,
    *,
    paths: Iterable[PurePosixPath],
    found: OrderedMapping[PurePosixPath, str],
    details: Iterable[str] = (),
) -> Key:
    return Key(
        content_digest(
            dumps((
                "documentation-inputs-v1",
                scope.prefix.as_posix(),
                sorted(
                    (path.as_posix(), found.get(path))
                    for path in FrozenOrderedSet(paths)
                ),
                FrozenList(details),
            )).encode(),
        ),
    )


@std.effect.do
def linked_digest(
    root: Path,
    *,
    scope: Scope,
) -> std.effect.Steps[Key, Malformed]:
    links = yield from (root >> link_texts(scope=scope))
    found = links.texts
    reached = FrozenOrderedSet(
        target.path
        for source in scope.sources
        for target in doc_links.reached(
            source, text=found.get(source, ""), files=scope.files
        )
    )
    return documents_digest(
        scope,
        paths=scope.sources + FrozenList(found),
        found=found,
        details=FrozenList(
            f"{'file' if path in scope.files else 'folder'} {path.as_posix()}"
            for path in sorted(reached)
        )
        + FrozenList(
            f"{reference.location} = {reference.definition}"
            for reference in links.references
        ),
    )


def glossary_digest(
    root: Path,
    *,
    scope: Scope,
) -> Effect[Key, Malformed]:
    paths = glossary.documents(scope)

    def digest(texts: OrderedMapping[PurePosixPath, str]) -> Key:
        return documents_digest(scope, paths=paths, found=texts)

    return glossary_texts(root, paths=paths) >> digest


@std.effect.do
def markdown_digest(
    root: Path,
    *,
    scope: Scope,
) -> std.effect.Steps[Key, Malformed]:
    source = yield from documents(root, scope=scope)
    return documents_digest(
        scope,
        paths=source.texts,
        found=source.texts,
        details=(
            *(
                ("specs", source.specs.folder.as_posix())
                if source.specs
                else ()
            ),
            "fixtures",
            *(folder.as_posix() for folder in source.fixtures),
            "generated",
            *source.generated.values(),
        ),
    )


def documentation_digest(
    context: Context,
    *,
    taken: Snapshot,
    digest: DocumentStep[Key],
) -> Effect[Key | None]:
    return scope_judged(digest, context=context, taken=taken) | Ok(None)


def documentation_check(
    context: Context,
    *,
    name: str,
    judge: DocumentStep[Outcome],
    digest: DocumentStep[Key],
) -> Check:
    step = partial(documented, check=name, judge=judge)
    taken = context.snapshot
    units = (
        Units(
            grain=ProjectedPart(
                scope=PartScope.WHOLE,
                digest=partial(
                    documentation_digest,
                    context,
                    taken=taken.value,
                    digest=digest,
                ),
            ),
        )
        if isinstance(taken, Ok)
        else WHOLE
    )
    return Check(
        name=name,
        run=worktree_step(context, step=step),
        checkers=checkers_of(step),
        units=units,
    )


def checks(context: Context) -> FrozenList[Check]:
    return FrozenList((
        documentation_check(
            context, name="doc-links", judge=linked, digest=linked_digest
        ),
        documentation_check(
            context, name="glossary", judge=defined, digest=glossary_digest
        ),
        documentation_check(
            context, name="markdown", judge=budgeted, digest=markdown_digest
        ),
    ))
