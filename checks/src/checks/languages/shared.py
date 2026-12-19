import hashlib
from dataclasses import replace
from enum import Enum, auto
from functools import partial
from importlib import resources
from json import dumps
from pathlib import Path, PurePosixPath
from re import escape
from typing import Final, Protocol, TypedDict, assert_never, final
lazy from collections.abc import Callable, Iterable, Iterator

from librarian.core.digests import content_digest
from librarian.core.keys import Key
from std.codec import json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.files import write_bytes
from std.record import record, stateful
from std.result import Err, Ok, Result, Steps, collected, do, value
from std.runtime import run
from std.schema import Malformed
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base import ast_grep
from checks.base.exceptions import RULES, ExceptedSources, RuleId
from checks.base.git_index import File, listed, project, project_entries
from checks.base.items import UNNAMED
from checks.base.pins import PinName
from checks.base.sides import language_of
from checks.base.values import (
    Failed,
    Outcome,
    Passed,
    Reason,
    Skipped,
    Verdict,
    summarized,
)
from checks.languages import architecture, skills
from checks.languages.judging import (
    Judge,
    applied,
    checkers_of,
    end_to_end_at,
    exceptions_at,
    readable,
    readable_texts,
    ruled,
    told,
    undecoded,
)
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import (
    Check,
    Command,
    Invocation,
    SeparateStreams,
    Whole,
)
from checks.plan.end_to_end import started
from checks.plan.parts import PartsFile, coverage, load
from checks.plan.skills import Unguided, drifted, unguided_line
from checks.plan.tools import Tool
from checks.plan.units import (
    EXCEPTED,
    WHOLE,
    PartScope,
    PerRule,
    ProjectedPart,
    Units,
    at_root,
    config_names,
    nearest,
)
from checks.plan.verdicts import FAILED, NOT_STARTED, stopped
from checks.rules.docs import doc_links, glossary
from checks.rules.docs.doc_links import scope_of
from checks.rules.repository import (
    generated,
    markdown,
    policy,
    script_mode,
    workflows,
)
from checks.rules.repository.markdown import Specs
from checks.rules.repository.script_mode import Modes
from checks.runtime.decoder import decode_yaml
from checks.runtime.git import scripts, shebangs, tracks_modes, worktree
from checks.runtime.package import languages
from checks.runtime.process import appended, captured
from checks.runtime.runner import log_of
from checks.runtime.schemas import DECODERS, decode_parts, known, staged
lazy from checks.base.comments import Source
lazy from checks.base.exceptions import Exceptions, Issue
lazy from checks.base.git_index import Entry, GitFailure, Snapshot
lazy from checks.base.schema import Records, Wanted
lazy from checks.base.sides import Language
lazy from checks.plan.declaration import Context, Step, WholeStep
lazy from checks.plan.end_to_end import EndToEndSuite
lazy from checks.plan.units import Config
lazy from checks.rules.docs.doc_links import Scope
lazy from checks.rules.repository import drift
lazy from checks.rules.repository.drift import Configuration
lazy from checks.rules.repository.policy import Policy
lazy from checks.runtime.package import Loader, Readers
lazy from checks.runtime.schemas import Decoders

SCC: Final = Tool(
    pin="SCC",
    version=FrozenList(("scc", "--version")),
)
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
NO_UVX: Final = Verdict(
    status=Skipped(reason=Reason(text="uvx not installed", fix="install uvx")),
)
RULE_CASES: Final = "rule-cases"
FETCHED: Final[FrozenOrderedDict[str, PinName]] = FrozenOrderedDict.of({
    "actionlint": "ACTIONLINT",
    "shellcheck": "SHELLCHECK",
})
ERRORS_AS_JSON: Final = "{{range $err := .}}{{json $err}}\\n{{end}}"

UNCOUNTED: Final = ".git,mutants,mutants.out,mutants.out.old,.stryker-tmp"

SKILLS: Final = "skills"


class RuleHeadDocument(TypedDict, extra_items=json.Value):
    id: RuleId
    language: str


@final
@record
class RuleHead:
    id: RuleId
    language: str


@final
@record
class ProjectRule:
    path: PurePosixPath
    config: PurePosixPath
    id: RuleId


def text_at(root: Path, *, path: PurePosixPath) -> str:
    match readable(root, path=path):
        case Ok(str() as found):
            return found
        case _:
            return ""


def head_of(text: str) -> RuleHead | None:
    match decode_yaml(text, RuleHeadDocument):
        case Ok({"id": rule, "language": language}):
            return RuleHead(id=rule, language=language)
        case _:
            return None


def grammar_of(head: RuleHead | None) -> ast_grep.Grammar | None:
    return (
        ast_grep.GRAMMARS.get(head.language.lower())
        if head is not None
        else None
    )


def writes_in(head: RuleHead, *, suffixes: Iterable[str]) -> bool:
    grammar = grammar_of(head)
    return grammar is not None and any(
        suffix in suffixes for suffix in grammar.suffixes
    )


def rule_files(folder: Path) -> FrozenList[Path]:
    return FrozenList(
        sorted(folder.glob("*.yml")) if folder.name == "rules" else (),
    )


def rules_in(
    context: Context,
    *,
    shipped: Iterable[str],
) -> OrderedMapping[str, Path]:
    found = FrozenList((
        *(rule for folder in shipped for rule in rule_files(Path(folder))),
        *(
            context.project / rule
            for rule in ast_grep.rules(tracked_paths(context)).configs
        ),
    ))
    return FrozenOrderedDict(
        (head.id, rule)
        for rule in found
        if (head := head_of(skills.text_of(rule))) is not None
    )


def rule_paths(
    context: Context,
    *,
    shipped: Iterable[str],
) -> OrderedMapping[str, PurePosixPath]:
    return FrozenOrderedDict(
        (rule, PurePosixPath(path))
        for rule, path in rules_in(context, shipped=shipped).items()
    )


def rules_units(
    context: Context,
    *,
    shipped: Iterable[str],
    config: Iterable[Config],
) -> Units:
    return Units(
        grain=PerRule(rules=partial(rule_paths, context, shipped=shipped)),
        config=FrozenList((
            EXCEPTED,
            at_root(CHECKS_TOML.as_posix(), "e2e"),
            *config,
        )),
        tool="ast-grep",
        configs=config_names(*ast_grep.CONFIGS),
    )


def accepted(
    context: Context,
    *,
    check: str,
    judge: Judge,
) -> Outcome | Verdict:
    match applied(context, check=check, judge=judge):
        case Outcome() as outcome if outcome.status:
            return told(context, check=check, outcome=outcome)
        case returned:
            return returned


@final
@stateful
class Standard:
    configuration: Configuration
    drift: Callable[[drift.Snapshot], Result[FrozenList[Issue], Malformed]]
    wanted: Callable[[drift.Snapshot], Iterator[Wanted]]
    readers: Readers


def sources_of(
    standard: Standard,
    *,
    texts: OrderedMapping[str, str],
) -> OrderedMapping[str, Source]:
    return FrozenOrderedDict(
        (file, standard.readers.parse(file, text=text))
        for file, text in texts.items()
        if policy.is_source(standard.configuration, file=PurePosixPath(file))
    )


def standard_wanted(
    asked: Policy,
    *,
    standard: Standard,
    found: OrderedMapping[str, str],
    records: Records,
) -> FrozenList[Wanted]:
    snapshot = policy.snapshot_of(asked, texts=found, records=records)
    return policy.wanted(
        asked,
        texts=found,
        records=records,
        configured=standard.wanted(snapshot),
    )


@do
def standard_run(
    asked: Policy,
    *,
    standard: Standard,
    found: OrderedMapping[str, str],
    held: Records,
) -> Steps[Outcome, Malformed]:
    snapshot = policy.snapshot_of(asked, texts=found, records=held)
    drifted = yield from standard.drift(snapshot)
    readers = standard.readers
    parsed = sources_of(standard, texts=snapshot.project)
    exceptions = policy.exceptions_of(found, records=held)
    judged = policy.Judged(
        drifted=drifted,
        parsed=parsed,
        sourced=FrozenList(readers.findings(snapshot, parsed=parsed)),
        suppressed=FrozenList(
            readers.suppressions(
                ExceptedSources(parsed=parsed, exceptions=exceptions),
            ),
        ),
    )
    return policy.run(asked, texts=found, records=held, judged=judged)


def policy_judged(
    asked: Policy,
    *,
    standard: Standard,
    decoders: Decoders,
    found: OrderedMapping[str, str],
) -> Result[Outcome, Malformed]:
    held = staged(
        decoders,
        want=partial(standard_wanted, asked, standard=standard, found=found),
    )
    return standard_run(asked, standard=standard, found=found, held=held)


@do
def policy_outcome(
    root: Path,
    *,
    asked: Policy,
    standard: Standard,
    decoders: Decoders,
) -> Steps[Outcome, Malformed]:
    exceptions = yield from exceptions_at(root)
    found = yield from readable_texts(
        root,
        paths=policy.paths(asked, exceptions=exceptions),
    )
    outcome = yield from policy_judged(
        asked,
        standard=standard,
        decoders=decoders,
        found=FrozenOrderedDict(
            (path.as_posix(), text) for path, text in found.items()
        ),
    )
    return outcome


def checked_policy(
    context: Context,
    *,
    standard: Standard,
    decoders: Decoders,
    paths: Iterable[PurePosixPath],
    resolved: OrderedMapping[str, str] | None = None,
) -> Verdict:
    asked = policy.asked(
        standard.configuration,
        standards=context.standards.as_posix(),
        files=paths,
        resolved=resolved,
        taken=context.snapshot,
    )
    return ruled(
        context,
        check="exceptions",
        judge=partial(
            policy_outcome,
            context.project,
            asked=asked,
            standard=standard,
            decoders=decoders,
        ),
    )


def policed(
    context: Context,
    *,
    standard: Standard,
    decoders: Decoders,
) -> Verdict:
    paths = listed(context.snapshot, globs=("*",))
    return checked_policy(
        context,
        standard=standard,
        decoders=decoders,
        paths=paths,
    )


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
        run=Whole(run=actionlint) if steps else NO_WORKFLOWS,
        checkers=checkers_of(actionlint),
        tools=FrozenList(FETCHED.values()),
        units=replace(
            WHOLE,
            configs=config_names(".shellcheckrc", "shellcheckrc"),
        ),
    )


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@do
def parts_of(
    context: Context,
    *,
    folder: Path,
) -> Steps[Iterator[PurePosixPath], Malformed]:
    text = yield from readable(folder, path=CHECKS_TOML)
    loaded = load(
        decode_parts(text) if text is not None else None,
        languages=FrozenList(context.languages),
    )
    return (part.path for part in loaded.entries)


@do
def markdown_paths_at(folder: Path) -> Steps[PartsFile, Malformed]:
    text = yield from readable(folder, path=CHECKS_TOML)
    match decode_parts(text) if text is not None else None:
        case Ok(found):
            return found
        case _:
            return PartsFile()


@do
def scoped(context: Context, *, taken: Snapshot) -> Steps[Scope, Malformed]:
    return scope_of(
        (entry.path for entry in taken.worktree),
        prefix=PurePosixPath(taken.prefix),
        parts=(yield from parts_of(context, folder=taken.root)),
    )


def owned(scope: Scope, *, entries: Iterable[Entry]) -> OrderedSequence[Entry]:
    return FrozenList(entry for entry in entries if scope.owns(entry.path))


def unworked(failure: GitFailure) -> Verdict:
    return Verdict(status=Skipped(reason=Reason(text=failure.message)))


def worktree_step(context: Context, *, step: WholeStep) -> Whole | Verdict:
    match context.snapshot:
        case Ok():
            return Whole(run=step)
        case Err(failure):
            return unworked(failure)
        case _:
            assert_never(context.snapshot)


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


def tracked(taken: Snapshot) -> FrozenList[Entry]:
    return taken.worktree if tracks_modes(taken.root) else FrozenList()


@do
def modes_of(
    context: Context,
    *,
    taken: Snapshot,
) -> Steps[Modes, GitFailure | Malformed]:
    scope = yield from scoped(context, taken=taken)
    index = owned(scope, entries=taken.index)
    worktree = owned(scope, entries=tracked(taken))
    staged = yield from shebangs(taken.root, among=index)
    unstaged = yield from scripts(taken.root, among=worktree)
    return Modes(
        index=FrozenList(files(index)),
        scripts=FrozenOrderedSet(staged),
        worktree=FrozenList(files(worktree)),
        worktree_scripts=unstaged,
        shebangs=FrozenOrderedDict.of(staged),
    )


def files(entries: Iterable[Entry]) -> Iterator[File]:
    return (
        File(path=entry.path, blob=f"{entry.mode} {entry.blob}")
        for entry in entries
    )


def executable(context: Context) -> Verdict:
    match context.snapshot:
        case Err(error):
            return unworked(error)
        case returned:
            taken = returned.value
    match modes_of(context, taken=taken):
        case Err(Malformed() as error):
            return undecoded(context, check="mode", error=error)
        case Err(error):
            return Verdict(status=Failed(reason=Reason(text=error.message)))
        case returned:
            checked_modes = returned.value

    @do
    def mode_outcome() -> Steps[Outcome, Malformed]:
        exceptions = yield from exceptions_at(taken.root)
        return script_mode.checked(checked_modes, exceptions=exceptions)

    return ruled(context, check="mode", judge=mode_outcome)


def project_paths(
    context: Context,
    *,
    taken: Snapshot,
) -> OrderedMapping[PurePosixPath, Language]:
    return FrozenOrderedDict(
        (entry.path, language)
        for entry in project(taken)
        if (language := language_of(entry.path, languages=context.languages))
    )


def declared_coverage(
    paths: OrderedMapping[PurePosixPath, Language],
    *,
    declared: str | None,
    excepted: Exceptions,
    languages: OrderedSequence[Language],
) -> Outcome:
    loaded = load(
        decode_parts(declared) if declared is not None else None,
        languages=languages,
    )
    return coverage(loaded, paths=paths, exceptions=excepted)


@do
def coverage_outcome(
    context: Context,
    *,
    taken: Snapshot,
) -> Steps[Outcome, Malformed]:
    return declared_coverage(
        project_paths(context, taken=taken),
        declared=(yield from readable(context.project, path=CHECKS_TOML)),
        excepted=(yield from exceptions_at(context.project)),
        languages=FrozenList(context.languages),
    )


def covered(context: Context) -> Verdict:
    match context.snapshot:
        case Err(error):
            return unworked(error)
        case returned:
            taken = returned.value

    return ruled(
        context,
        check="parts",
        judge=partial(coverage_outcome, context, taken=taken),
    )


def duplication(context: Context, *, formats: str) -> Check:
    config = Path(str(resources.files("checks") / "jscpd.json")).as_posix()
    return Check(
        name="duplication",
        checkers=checkers_of(duplication),
        run=Command(
            argv=FrozenList((
                "npx",
                "-y",
                f"jscpd@{context.pins.JSCPD}",
                "--config",
                config,
                "--format",
                formats,
                "--silent",
                ".",
            )),
        ),
        tools=FrozenList(("JSCPD",)),
        shipped=FrozenList((config,)),
    )


def volume(extensions: str) -> Check:
    return Check(
        name="volume",
        checkers=checkers_of(volume),
        run=Command(
            argv=FrozenList((
                "scc",
                "--exclude-dir",
                UNCOUNTED,
                "--include-ext",
                extensions,
                "--no-cocomo",
                ".",
            )),
        ),
        tools=FrozenList(("SCC",)),
    )


def logged_text(path: Path) -> str:
    return path.read_bytes().decode(errors="replace") if path.is_file() else ""


class ItemMatching(Enum):
    NAMED = auto()
    UNNAMED = auto()


@final
@record
class Scan:
    config: str
    files: FrozenOrderedSet[PurePosixPath]
    item_matching: ItemMatching


type Scans = Callable[[Context], OrderedSequence[Scan] | Verdict]


def written_in(
    context: Context,
    *,
    language: Language,
) -> Iterator[PurePosixPath]:
    match context.snapshot:
        case Err():
            return iter(())
        case returned:
            taken = returned.value
    return (
        entry.path
        for entry in project(taken)
        if language_of(entry.path, languages=context.languages) == language
    )


def ast_grep_cli(context: Context) -> FrozenList[str]:
    return FrozenList((
        "uvx",
        "-q",
        "--from",
        f"ast-grep-cli=={context.pins.AST_GREP}",
        "ast-grep",
    ))


def scan_report(
    context: Context,
    *,
    report_suffix: str,
    scan: Scan,
    selected: Iterable[str],
) -> Result[str, Verdict]:
    output = context.logs / f"ast-grep-{report_suffix}.jsonl"
    status = captured(
        context,
        argv=(
            *ast_grep_cli(context),
            "scan",
            "--config",
            scan.config,
            *selected,
            "--json=stream",
            "--include-metadata",
            "--",
            *map(str, scan.files),
        ),
        output=output,
        log=log_of(context, name=RULES),
    )
    stop = stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)
    if stop is not None:
        return Err(stop)
    return Ok(logged_text(output))


def ast_grep_report(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> str | Verdict:
    reports = collected(
        scan_report(
            context,
            report_suffix=str(number),
            scan=scan,
            selected=ast_grep.WITHOUT_ITEMS,
        )
        for number, scan in enumerate(scans)
        if scan.files
    )
    return reports.error if isinstance(reports, Err) else "".join(reports.value)


@do
def item_report(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> Steps[str, Verdict | Malformed]:
    exceptions = yield from exceptions_at(context.project)
    named = FrozenList(
        replace(
            scan,
            files=FrozenOrderedSet(
                ast_grep.named_files(scan.files, exceptions=exceptions)
            ),
        )
        for scan in scans
        if scan.item_matching is ItemMatching.NAMED
    )
    reports = collected(
        scan_report(
            context,
            report_suffix=f"items-{number}",
            scan=scan,
            selected=ast_grep.ONLY_ITEMS,
        )
        for number, scan in enumerate(named)
        if scan.files
    )
    return "".join((yield from reports))


def unexcepted(
    rule: str,
    *,
    files: Iterable[PurePosixPath],
    exceptions: Exceptions,
) -> Iterator[PurePosixPath]:
    globs = FrozenList(exceptions.paths(rule))
    return (
        path
        for path in files
        if not exceptions.covers(rule, path=path, item=UNNAMED)
        and not any(glob.matches(path) for glob in globs)
    )


NO_FIX_EXCLUSIONS: Final[
    OrderedMapping[str, FrozenOrderedSet[PurePosixPath]]
] = FrozenOrderedDict()


def fix_runs(
    scan: Scan,
    *,
    exceptions: Exceptions,
    excluded: OrderedMapping[
        str, FrozenOrderedSet[PurePosixPath]
    ] = NO_FIX_EXCLUSIONS,
) -> OrderedMapping[FrozenList[PurePosixPath], FrozenList[str]]:
    kept = FrozenList(
        (
            rule.stem,
            FrozenList(
                path
                for path in unexcepted(
                    rule.stem, files=scan.files, exceptions=exceptions
                )
                if path not in excluded.get(rule.stem, ())
            ),
        )
        for rule in sorted(Path(scan.config).parent.glob("rules/*.yml"))
    )
    return FrozenOrderedDict(
        (
            files,
            FrozenList(
                rule for rule, kept_files in kept if kept_files == files
            ),
        )
        for files in FrozenOrderedSet(files for _, files in kept if files)
    )


def rewritten(
    context: Context,
    *,
    config: str,
    rules: Iterable[str],
    files: OrderedSequence[PurePosixPath],
) -> Verdict | None:
    ids = "|".join(escape(rule) for rule in rules)
    status = appended(
        context,
        argv=(
            *ast_grep_cli(context),
            "scan",
            "--config",
            config,
            "--update-all",
            "--filter",
            f"^(?:{ids})$",
            "--",
            *map(str, files),
        ),
        log=log_of(context, name=RULES),
    )
    return stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)


def rules_fixed(
    context: Context,
    *,
    scans: Iterable[Scan],
    exceptions: Exceptions,
    excluded: OrderedMapping[
        str, FrozenOrderedSet[PurePosixPath]
    ] = NO_FIX_EXCLUSIONS,
) -> Verdict:
    stops = (
        rewritten(context, config=scan.config, rules=rules, files=files)
        for scan in scans
        for files, rules in fix_runs(
            scan, exceptions=exceptions, excluded=excluded
        ).items()
    )
    return next(filter(None, stops), Verdict(status=Passed()))


def tracked_paths(context: Context) -> OrderedSequence[PurePosixPath]:
    return FrozenList(entry.path for entry in project_entries(context.snapshot))


def standards_ids(scans: Iterable[Scan]) -> OrderedMapping[str, str]:
    return FrozenOrderedDict(
        (head.id, rule.as_posix())
        for scan in scans
        for rule in sorted(Path(scan.config).parent.glob("rules/*.yml"))
        if (head := head_of(skills.text_of(rule))) is not None
    )


def foreign_rules(
    context: Context,
    *,
    scans: Iterable[Scan],
) -> OrderedMapping[PurePosixPath, PurePosixPath]:
    own = FrozenOrderedSet(Path(scan.config).resolve() for scan in scans)
    return FrozenOrderedDict(
        (rule, config)
        for rule, config in ast_grep.rules(
            tracked_paths(context),
        ).configs.items()
        if (context.project / config).resolve() not in own
    )


def applying(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
    files: Iterable[PurePosixPath],
) -> OrderedSequence[ProjectRule]:
    suffixes = FrozenOrderedSet(path.suffix for path in files)
    return FrozenList(
        ProjectRule(path=rule, config=config, id=head.id)
        for rule, config in foreign_rules(context, scans=scans).items()
        if (head := head_of(text_at(context.project, path=rule))) is not None
        and writes_in(head, suffixes=suffixes)
    )


def reused(
    applied: Iterable[ProjectRule],
    *,
    taken: OrderedMapping[str, str],
) -> Iterator[str]:
    return (
        (
            f"{rule.path}: project rule `{rule.id}` reuses the id of the"
            f" standards rule {standard}; fix: give the project rule its"
            " own id"
        )
        for rule in applied
        if (standard := taken.get(rule.id)) is not None
    )


def with_project(
    context: Context,
    *,
    scans: OrderedSequence[Scan],
) -> FrozenList[Scan] | Verdict:
    files = FrozenOrderedSet(path for scan in scans for path in scan.files)
    applied = applying(context, scans=scans, files=files)
    if clashes := FrozenList(reused(applied, taken=standards_ids(scans))):
        return told(context, check=RULES, outcome=summarized(clashes))
    return FrozenList((
        *scans,
        *(
            Scan(
                config=(context.project / config).as_posix(),
                files=files,
                item_matching=ItemMatching.UNNAMED,
            )
            for config in FrozenOrderedSet(rule.config for rule in applied)
        ),
    ))


def picked(
    files: Iterable[PurePosixPath],
    *,
    selected: Iterable[str],
) -> Iterator[PurePosixPath]:
    wanted = FrozenOrderedSet(map(PurePosixPath, selected))
    if not wanted:
        return iter(files)
    return (path for path in files if path in wanted)


def selected_scans(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> FrozenList[Scan] | Verdict:
    standard = scans(context)
    match standard:
        case Verdict():
            return standard
        case _:
            pass
    return with_project(
        context,
        scans=FrozenList(
            replace(
                scan,
                files=FrozenOrderedSet(picked(scan.files, selected=selected)),
            )
            for scan in standard
        ),
    )


def as_scan_result[T](found: T | Verdict) -> Result[T, Verdict]:
    match found:
        case Verdict():
            return Err(found)
        case _:
            return Ok(found)


@do
def scan_reports(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
) -> Steps[ast_grep.Scanned, Verdict | Malformed]:
    found = yield from as_scan_result(
        selected_scans(context, scans=scans, selected=selected)
    )
    report = yield from as_scan_result(ast_grep_report(context, scans=found))
    items = yield from item_report(context, scans=found)
    return ast_grep.Scanned(
        report=report,
        files=FrozenList(path for scan in found for path in scan.files),
        rules=FrozenOrderedSet(
            rule.stem
            for scan in found
            for rule in Path(scan.config).parent.glob("rules/*.yml")
        ),
        items=items,
    )


def scan_failed(context: Context, *, error: Verdict | Malformed) -> Verdict:
    match error:
        case Verdict():
            return error
        case _:
            return undecoded(context, check=RULES, error=error)


type MatchAdjustment = Callable[
    [OrderedSequence[ast_grep.Match]], OrderedSequence[ast_grep.Match]
]


@final
@stateful
class ScanPolicy:
    allowed: Callable[[ast_grep.Match], bool] | None = None
    adjust: MatchAdjustment | None = None
    additional_rules: FrozenOrderedSet[str] = FrozenOrderedSet[str]()

    def adjusted(
        self,
        matched: OrderedSequence[ast_grep.Match],
    ) -> OrderedSequence[ast_grep.Match]:
        kept = (
            FrozenList(match for match in matched if not allowed(match))
            if (allowed := self.allowed) is not None
            else matched
        )
        return self.adjust(kept) if self.adjust is not None else kept


STANDARD_SCAN: Final = ScanPolicy()


def scanned(
    context: Context,
    *,
    scans: Scans,
    selected: OrderedSequence[str],
    policy: ScanPolicy = STANDARD_SCAN,
) -> Verdict:
    match end_to_end_at(context):
        case Err(error):
            return undecoded(context, check=RULES, error=error)
        case loaded:
            suites = loaded.value
    if suites.problems:
        return told(context, check=RULES, outcome=summarized(suites.problems))
    match scan_reports(context, scans=scans, selected=selected):
        case Err(error):
            return scan_failed(context, error=error)
        case loaded:
            judged = loaded.value

    @do
    def scan_outcome() -> Steps[Outcome, Malformed]:
        exceptions = yield from exceptions_at(context.project)
        outcome = yield from rules_outcome(
            judged,
            exceptions=exceptions,
            records=known(
                DECODERS,
                wanted=ast_grep.wanted(judged.report, items=judged.items),
            ),
            suites=suites.suites,
            policy=policy,
        )
        return outcome

    return ruled(context, check=RULES, judge=scan_outcome)


@do
def rules_outcome(
    scanned: ast_grep.Scanned,
    *,
    exceptions: Exceptions,
    records: Records,
    suites: OrderedSequence[EndToEndSuite],
    policy: ScanPolicy,
) -> Steps[Outcome, Malformed]:
    matched = yield from ast_grep.named(
        scanned.report,
        items=scanned.items,
        records=records,
    )
    return ast_grep.judged(
        started(policy.adjusted(matched), suites=suites),
        scanned=replace(scanned, rules=scanned.rules | policy.additional_rules),
        exceptions=exceptions,
    )


@do
def ruled_files(context: Context) -> Steps[ast_grep.Rules, Malformed]:
    match context.snapshot:
        case Err():
            return ast_grep.rules(())
        case returned:
            taken = returned.value
    scope = yield from scoped(context, taken=taken)
    return ast_grep.rules(
        FrozenList(
            entry.path.relative_to(taken.prefix)
            for entry in owned(scope, entries=taken.worktree)
            if entry.path.is_relative_to(taken.prefix)
        ),
    )


def failing(
    context: Context,
    *,
    config: PurePosixPath,
    rules: Iterable[PurePosixPath],
) -> Result[PurePosixPath | None, Verdict]:
    ids = "|".join(escape(rule.stem) for rule in rules)
    status = appended(
        context,
        argv=(
            *ast_grep_cli(context),
            "test",
            "--config",
            config.as_posix(),
            "--skip-snapshot-tests",
            "--filter",
            f"^(?:{ids})$",
        ),
        log=log_of(context, name=RULE_CASES),
        cwd=context.project.as_posix(),
    )
    if status == NOT_STARTED:
        return Err(NO_UVX)
    return Ok(config if status else None)


def unguided_rules(
    context: Context,
    *,
    selected: Iterable[PurePosixPath],
) -> OrderedMapping[PurePosixPath, Unguided]:
    return FrozenOrderedDict(
        (rule, guide)
        for rule in selected
        if (guide := skills.rule_guide(context.project / rule)) is not None
    )


def cased(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    match ruled_files(context):
        case Err(error):
            return undecoded(context, check=RULE_CASES, error=error)
        case loaded:
            configs = loaded.value.configs
    chosen = FrozenList(map(PurePosixPath, selected))
    grouped = FrozenOrderedDict(
        (
            config,
            FrozenList(rule for rule in chosen if configs.get(rule) == config),
        )
        for config in FrozenOrderedSet(configs.get(rule) for rule in chosen)
        if config is not None
    )
    match collected(
        failing(context, config=config, rules=rules)
        for config, rules in grouped.items()
    ):
        case Err(error):
            return error
        case returned:
            configs_found = returned.value
    unguided = unguided_rules(context, selected=chosen)
    lines = FrozenList(
        unguided_line(path.as_posix(), rule=path.stem, guide=guide)
        for path, guide in unguided.items()
    )
    path: Path = log_of(context, name=RULE_CASES)
    with path.open("ab") as log:
        _ = log.write("".join(f"{line}\n" for line in lines).encode())
    failed = FrozenList(
        config for config in configs_found if config is not None
    )
    if not failed and not unguided:
        return Verdict(status=Passed())
    return Verdict(
        status=Failed(),
        passed=FrozenOrderedSet(
            rule.as_posix()
            for config, rules in grouped.items()
            if config not in failed
            for rule in rules
            if rule not in unguided
        ),
    )


def rule_cases(context: Context) -> FrozenList[Check]:
    match ruled_files(context):
        case Err():
            rules = FrozenList()
        case loaded:
            rules = FrozenList(map(str, loaded.value.configs))
            if not rules:
                return FrozenList()
    return FrozenList((
        Check(
            name=RULE_CASES,
            run=Whole(run=partial(cased, selected=rules)),
            checkers=checkers_of(cased),
            tools=FrozenList(("AST_GREP",)),
            units=replace(WHOLE, configs=config_names(*ast_grep.CONFIGS)),
        ),
    ))


@do
def skills_taught(
    context: Context,
    *,
    loaders: OrderedMapping[str, Loader],
) -> Steps[skills.Taught, Malformed]:
    return skills.taught(
        context.project,
        standards=str(context.standards),
        loaders=loaders,
        exceptions=(yield from exceptions_at(context.project)),
        paths=tracked_paths(context),
    )


def skills_drifted(
    context: Context,
    *,
    loaders: OrderedMapping[str, Loader],
) -> Verdict:
    match context.snapshot:
        case Err(error):
            return unworked(error)
        case returned:
            taken = returned.value
    committed = skills.committed(
        context.project,
        paths=(entry.path for entry in project(taken)),
    )
    return ruled(
        context,
        check=SKILLS,
        judge=partial(
            skills_judged,
            context=context,
            loaders=loaders,
            committed=committed,
        ),
    )


@do
def skills_judged(
    *,
    context: Context,
    loaders: OrderedMapping[str, Loader],
    committed: OrderedMapping[PurePosixPath, str],
) -> Steps[Outcome, Malformed]:
    found = yield from skills_taught(context, loaders=loaders)
    wanted = yield from skills.wanted(found, context=context)
    return drifted(wanted, committed=committed)


def skills_check(
    context: Context,
    *,
    loaders: OrderedMapping[str, Loader],
) -> Check:
    tools: FrozenList[PinName]
    match skills_taught(context, loaders=loaders):
        case Err():
            tools = FrozenList()
        case loaded:
            tools = FrozenList(
                formatter.pin for formatter in loaded.value.formatters
            )
    return Check(
        name=SKILLS,
        run=worktree_step(
            context,
            step=partial(skills_drifted, loaders=loaders),
        ),
        checkers=checkers_of(skills_drifted),
        units=WHOLE,
        tools=tools,
    )


def piped(
    context: Context,
    *,
    argv: Iterable[str],
    text: str,
) -> Result[str, Malformed]:
    arguments = FrozenList(argv)
    finished = context.tools.run(
        Invocation(
            argv=arguments,
            cwd=context.project.as_posix(),
            env=context.environment,
            streams=SeparateStreams(stdin=text.encode()),
        ),
    )
    if finished.status:
        shown = " ".join(arguments)
        told = finished.stderr.decode(errors="replace").strip()
        fix = "fix: make the formatter run"
        message = f"`{shown}` exited {finished.status}: {told}; {fix}"
        return Err(Malformed(message=message))
    return Ok(finished.stdout.decode())


def into(
    context: Context,
    *,
    check: str,
    name: str,
    argv: Iterable[str],
) -> int:
    output = context.logs / name
    return captured(
        context,
        argv=argv,
        output=output,
        log=log_of(context, name=check),
    )


def shipped_standards(
    configuration: Configuration,
    *,
    standards: Path,
) -> Iterator[str]:
    home = Path(configuration.home) if configuration.home else standards
    return (
        (home / path).as_posix()
        for path in (*configuration.standards, *configuration.rule_folders)
    )


def repository_checks(
    context: Context,
    *,
    policy: WholeStep,
    scan: Step,
    rule_config: Iterable[Config] = (),
    shipped: Iterable[str] = (),
) -> FrozenList[Check]:
    shipped_paths = FrozenList(shipped)
    worktree_checks = FrozenOrderedDict[str, WholeStep]((
        ("mode", executable),
        ("parts", covered),
    ))
    return FrozenList((
        Check(
            name="exceptions",
            run=Whole(run=policy),
            checkers=checkers_of(policy),
            shipped=shipped_paths,
        ),
        Check(
            name=RULES,
            run=scan,
            checkers=checkers_of(scan),
            units=rules_units(
                context, shipped=shipped_paths, config=rule_config
            ),
            tools=FrozenList(("AST_GREP",)),
        ),
        workflow(context),
        *rule_cases(context),
        documentation_check(
            context, name="doc-links", judge=linked, digest=linked_digest
        ),
        documentation_check(
            context, name="glossary", judge=defined, digest=glossary_digest
        ),
        documentation_check(
            context, name="markdown", judge=budgeted, digest=markdown_digest
        ),
        *(
            Check(
                name=check,
                run=worktree_step(context, step=step),
                checkers=checkers_of(step),
                units=WHOLE,
            )
            for check, step in worktree_checks.items()
        ),
        skills_check(context, loaders=languages()),
    ))


def manifest(name: str) -> FrozenList[Config]:
    return FrozenList((nearest(name),))
