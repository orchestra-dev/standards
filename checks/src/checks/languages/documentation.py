from functools import partial
from json import dumps
from pathlib import Path, PurePosixPath
from typing import Protocol, final
lazy from collections.abc import Iterable

from librarian.core.digests import content_digest
from librarian.core.keys import Key
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.files import write_bytes
from std.record import record
from std.result import Err, Ok, Result, Steps, collected, do, value
from std.runtime import run
from std.schema import Malformed

from checks.base.values import Outcome, Verdict, summarized
from checks.languages import architecture
from checks.languages.checkout import scoped, unworked, worktree_step
from checks.languages.judging import (
    checkers_of,
    readable,
    readable_texts,
    ruled,
)
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Check
from checks.plan.parts import PartsFile
from checks.plan.units import WHOLE, PartScope, ProjectedPart, Units
from checks.rules.docs import doc_links, glossary
from checks.rules.docs.doc_links import scope_of
from checks.rules.repository import generated, markdown
from checks.rules.repository.markdown import Specs
from checks.runtime.git import worktree
from checks.runtime.schemas import decode_parts
lazy from checks.base.git_index import GitFailure, Snapshot
lazy from checks.plan.declaration import Context
lazy from checks.rules.docs.doc_links import Scope


@do
def markdown_paths_at(folder: Path) -> Steps[PartsFile, Malformed]:
    text = yield from readable(folder, path=CHECKS_TOML)
    match decode_parts(text) if text is not None else None:
        case Ok(found):
            return found
        case _:
            return PartsFile()


@do
def link_texts(
    root: Path,
    *,
    scope: Scope,
) -> Steps[OrderedMapping[PurePosixPath, str], Malformed]:
    sources = yield from readable_texts(root, paths=scope.sources)
    targets = yield from readable_texts(
        root, paths=doc_links.targets(scope, sources=sources)
    )
    return sources | targets


@do
def linked(root: Path, *, scope: Scope) -> Steps[Outcome, Malformed]:
    return summarized(
        doc_links.findings(
            scope, texts=(yield from link_texts(root, scope=scope))
        ),
    )


@do
def generated_bodies(
    folder: Path,
    *,
    texts: Iterable[str],
) -> Steps[FrozenOrderedDict[str, str], Malformed]:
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


@do
def documents(root: Path, *, scope: Scope) -> Steps[Documents, Malformed]:
    allowed = yield from markdown_paths_at(root)
    specs = allowed.specs if isinstance(allowed.specs, Specs) else None
    fixtures = allowed.fixtures or FrozenList()
    paths = (
        path
        for path in scope.sources
        if markdown.judged(path, specs=specs, fixtures=fixtures)
    )
    texts = yield from readable_texts(root, paths=paths)
    bodies = yield from generated_bodies(
        root / scope.prefix, texts=texts.values()
    )
    return Documents(
        specs=specs, fixtures=fixtures, texts=texts, generated=bodies
    )


@do
def budgeted(root: Path, *, scope: Scope) -> Steps[Outcome, Malformed]:
    source = yield from documents(root, scope=scope)
    return markdown.budgeted(
        source.texts,
        prefix=scope.prefix,
        specs=None,
        generated=source.generated,
    )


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


@do
def generate(folder: Path, *, name: str) -> Steps[FrozenList[str], Malformed]:
    taken = yield from worktree(folder).failing_as(unreadable_repository)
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
        rewritten_file(path, text=text, name=name, body=body)
        for path, text in source.texts.items()
    )
    files = FrozenOrderedDict(
        (path, text) for path, text in changed if text != source.texts.get(path)
    )
    written = yield from write_generated(taken.root, files=files)
    return written


@do
def write_generated(
    folder: Path,
    *,
    files: OrderedMapping[PurePosixPath, str],
) -> Steps[FrozenList[str], Malformed]:
    for path, text in files.items():
        match run(
            write_bytes(folder / path, text.encode(), mode="replace"),
            core_limit=1,
        ):
            case Err(error):
                yield from Err(Malformed(message=f"{path}: {error}"))
            case _:
                pass
    return FrozenList(str(path) for path in files)


@do
def defined(root: Path, *, scope: Scope) -> Steps[Outcome, Malformed]:
    return glossary.run(
        scope,
        texts=(
            yield from readable_texts(root, paths=glossary.documents(scope))
        ),
    )


class ScopeJudge(Protocol):
    @staticmethod
    def __call__(
        root: Path,
        /,
        *,
        scope: Scope,
    ) -> Result[Outcome, Malformed]: ...


@do
def scope_judged(
    judge: ScopeJudge,
    *,
    context: Context,
    taken: Snapshot,
) -> Steps[Outcome, Malformed]:
    scope = yield from scoped(context, taken=taken)
    outcome = yield from judge(taken.root, scope=scope)
    return outcome


def documented(context: Context, *, check: str, judge: ScopeJudge) -> Verdict:
    match context.snapshot:
        case Err(error):
            return unworked(error)
        case returned:
            taken = returned.value
    return ruled(
        context,
        check=check,
        judge=partial(
            scope_judged,
            judge,
            context=context,
            taken=taken,
        ),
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


@do
def linked_digest(root: Path, *, scope: Scope) -> Steps[Key, Malformed]:
    found = yield from link_texts(root, scope=scope)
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
        ),
    )


@do
def glossary_digest(root: Path, *, scope: Scope) -> Steps[Key, Malformed]:
    paths = glossary.documents(scope)
    return documents_digest(
        scope, paths=paths, found=(yield from readable_texts(root, paths=paths))
    )


@do
def markdown_digest(root: Path, *, scope: Scope) -> Steps[Key, Malformed]:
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


class DocumentDigest(Protocol):
    @staticmethod
    def __call__(root: Path, /, *, scope: Scope) -> Result[Key, Malformed]: ...


def documentation_digest(
    context: Context,
    *,
    taken: Snapshot,
    digest: DocumentDigest,
) -> Key | None:

    @do
    def projected() -> Steps[Key, Malformed]:
        scope = yield from scoped(context, taken=taken)
        key = yield from digest(taken.root, scope=scope)
        return key

    return value(projected() | Ok(None))


def documentation_check(
    context: Context,
    *,
    name: str,
    judge: ScopeJudge,
    digest: DocumentDigest,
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
