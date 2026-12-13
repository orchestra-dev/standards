import hashlib
from dataclasses import replace
from functools import cache, partial
from operator import contains
from pathlib import Path, PurePosixPath
from re import escape
from typing import Final, Protocol, TypedDict, assert_never, final
lazy from collections.abc import (
    Callable,
    Container,
    Iterable,
    Mapping,
    Sequence,
)

from librarian.core.settings import ROOT_KEY
from librarian.core.tree import RepoPath, Segment, parse_path
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result, collected
from std.schema import JsonValue, Malformed
lazy from librarian.core import tree

from checks.base import ast_grep
from checks.base.exceptions import EXCEPTIONS, RULES, ExceptedSources
from checks.base.git_index import File, listed, project, project_entries
from checks.base.guidance import generated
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
from checks.languages import skills
from checks.languages.judging import (
    Judge,
    applied,
    checkers_of,
    end_to_end_at,
    exceptions_at,
    read,
    readable,
    ruled,
    texts,
    told,
)
from checks.plan.command_checks import CHECKS_TOML
from checks.plan.declaration import Check, Command, Invocation, Whole
from checks.plan.end_to_end import started
from checks.plan.parts import SPECS, PartsFile, coverage, load
from checks.plan.reads import (
    CORPUS,
    EXCEPTED,
    Aspect,
    AtRoot,
    Base,
    Body,
    Claims,
    Companion,
    Companions,
    Config,
    Corpus,
    FieldKeyed,
    Grain,
    Matching,
    Named,
    Nearest,
    Presence,
    every_file,
    setting_path,
)
from checks.plan.skills import Unguided, drifted, unguided_line
from checks.plan.tools import Tool
from checks.plan.verdicts import FAILED, NOT_STARTED, stopped
from checks.rules.docs import doc_links, glossary
from checks.rules.docs.doc_links import scope_of
from checks.rules.repository import markdown, policy, script_mode, workflows
from checks.rules.repository.markdown import Specs
from checks.rules.repository.script_mode import Modes
from checks.runtime.decoder import decode_yaml
from checks.runtime.git import scripts, shebangs, tracks_modes
from checks.runtime.package import languages
from checks.runtime.process import appended, captured
from checks.runtime.runner import log_of
from checks.runtime.schemas import DECODERS, decode_parts, known, staged
lazy from checks.base.comments import Source
lazy from checks.base.exceptions import Exceptions, Issue
lazy from checks.base.git_index import Entry, GitFailure, Snapshot
lazy from checks.base.schema import Records, Wanted
lazy from checks.base.sides import Language
lazy from checks.plan.declaration import Context, WholeStep
lazy from checks.plan.end_to_end import EndToEndSuite
lazy from checks.plan.reads import Keying, Locate, Reading
lazy from checks.rules.docs.doc_links import Scope
lazy from checks.rules.repository import drift
lazy from checks.rules.repository.drift import Configuration
lazy from checks.rules.repository.policy import Policy
lazy from checks.runtime.package import Loader, Readers
lazy from checks.runtime.schemas import Decoders

SCC: Final = Tool(
    pin="SCC",
    version=FrozenList(("scc", "--version")),
    install="go install github.com/boyter/scc/v4@v{}",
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
    status=Skipped(reason=Reason(text="no workflows in .github/workflows"))
)
NO_UVX: Final = Verdict(
    status=Skipped(reason=Reason(text="uvx not installed", fix="install uvx"))
)
RULE_CASES: Final = "rule-cases"
FETCHED: Final[FrozenOrderedDict[str, PinName]] = FrozenOrderedDict({
    "actionlint": "ACTIONLINT",
    "shellcheck": "SHELLCHECK",
})
ERRORS_AS_JSON: Final = "{{range $err := .}}{{json $err}}\\n{{end}}"

UNCOUNTED: Final = ".git,mutants,mutants.out,mutants.out.old,.stryker-tmp"

SPECS_SETTING: Final = Config(
    file=AtRoot(name=Segment(CHECKS_TOML)),
    under=setting_path(SPECS),
    without=FrozenList(),
)
SUITES: Final = FieldKeyed(
    file=AtRoot(name=Segment(CHECKS_TOML)),
    under=setting_path("e2e"),
    field=EXCEPTED.field,
)
WHOLE_PART: Final = Corpus(readings=FrozenList((Body(),)))


def table(name: str) -> Config:
    return Config(
        file=Nearest(name=Segment(name)), under=ROOT_KEY, without=FrozenList()
    )


EXCEPTIONS_TABLE: Final = table(EXCEPTIONS)
PARTS: Final = Corpus(
    readings=FrozenList((Presence(), table(CHECKS_TOML), EXCEPTIONS_TABLE))
)
SKILLS: Final = "skills"


class RuleHeadDocument(TypedDict, extra_items=JsonValue):
    id: str
    language: str


@final
@record
class RuleHead:
    id: str
    language: str


@final
@record
class ProjectRule:
    path: str
    config: str
    id: str


@final
@record
class RuleUse:
    suffixes: FrozenOrderedSet[str] | None
    reads: FrozenList[str]


def companions_at(
    paths: Iterable[str | PurePosixPath], *, aspect: Aspect
) -> FrozenList[Companion]:
    return FrozenList(
        Companion(path=parsed, aspect=aspect)
        for path in paths
        if isinstance(parsed := parse_path(str(path)), RepoPath)
    )


def text_at(root: str, *, path: str) -> str:
    match readable(root, path=path):
        case Ok(str() as found):
            return found
        case _:
            return ""


def head_of(text: str) -> RuleHead | None:
    match decode_yaml(text, schema=RuleHeadDocument):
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


def writes_in(head: RuleHead, *, suffixes: Container[str]) -> bool:
    grammar = grammar_of(head)
    return grammar is not None and any(
        suffix in suffixes for suffix in grammar.suffixes
    )


def suffixes_of(text: str) -> FrozenOrderedSet[str] | None:
    grammar = grammar_of(head_of(text))
    return grammar.suffixes if grammar is not None else None


def rule_uses(root: str, *, paths: Sequence[str]) -> FrozenList[RuleUse]:
    found = ast_grep.rules(paths)
    return FrozenList(
        RuleUse(
            suffixes=suffixes_of(text_at(root, path=rule)),
            reads=FrozenList((
                rule,
                *(
                    path
                    for path in reads
                    if path != ast_grep.case_of(PurePosixPath(rule))
                ),
            )),
        )
        for rule, reads in found.reads.items()
    )


def applied_rules(
    suffix: str, *, uses: Callable[[], Sequence[RuleUse]]
) -> FrozenList[Companion]:
    return companions_at(
        FrozenOrderedSet(
            path
            for use in uses()
            if use.suffixes is None or suffix in use.suffixes
            for path in use.reads
        ),
        aspect=Aspect.CONTENT,
    )


def rule_companions(
    file: tree.File, *, applied: Callable[[str], FrozenList[Companion]]
) -> FrozenList[Companion]:
    return applied(PurePosixPath(str(file.path)).suffix)


def rules_keying(context: Context, *, reads: Sequence[Reading]) -> Keying:
    match context.snapshot:
        case Ok(taken):
            uses = cache(
                partial(
                    rule_uses,
                    taken.root,
                    paths=FrozenList(entry.path for entry in taken.worktree),
                )
            )
            applied = cache(partial(applied_rules, uses=uses))
            return Claims(
                grain=Grain.FILE,
                readings=FrozenList((
                    Body(),
                    Companions(
                        find=lambda: partial(rule_companions, applied=applied)
                    ),
                    EXCEPTED,
                    SUITES,
                    *reads,
                )),
            )
        case _:
            return CORPUS


def link_companions(
    file: tree.File, *, root: str, files: OrderedSet[PurePosixPath]
) -> FrozenList[Companion]:
    source = PurePosixPath(str(file.path))
    targets = doc_links.reached(
        source, text=text_at(root, path=str(source)), files=files
    )
    return FrozenList(
        companion
        for target in targets
        for companion in companions_at(
            (target.path,),
            aspect=Aspect.CONTENT if target.headings else Aspect.PRESENCE,
        )
    )


def glossary_companions(
    file: tree.File, *, files: OrderedSet[PurePosixPath]
) -> FrozenList[Companion]:
    found = glossary.glossary_path(
        PurePosixPath(str(file.path)).parent, files=files
    )
    return companions_at(
        (found,) if found is not None else (), aspect=Aspect.CONTENT
    )


def inside(
    paths: Iterable[PurePosixPath], *, prefix: PurePosixPath
) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        str(path.relative_to(prefix))
        for path in paths
        if path.is_relative_to(prefix)
    )


def documents_keyed(
    context: Context, *, taken: Snapshot
) -> FrozenOrderedDict[str, Keying]:
    scope = scoped(context, taken=taken)
    sources = inside(scope.sources, prefix=scope.prefix)
    governed = inside(glossary.documents(scope), prefix=scope.prefix)
    links = partial(link_companions, root=taken.root, files=scope.files)
    return FrozenOrderedDict({
        "doc-links": Claims(
            grain=Grain.FILE,
            readings=FrozenList((Body(), Companions(find=lambda: links))),
            files=Matching(wanted=partial(contains, sources)),
        ),
        "glossary": Claims(
            grain=Grain.FILE,
            readings=FrozenList((
                Body(),
                Companions(
                    find=lambda: partial(glossary_companions, files=scope.files)
                ),
            )),
            files=Matching(wanted=partial(contains, governed)),
        ),
        "markdown": Claims(
            grain=Grain.FILE,
            readings=FrozenList((
                Body(),
                SPECS_SETTING,
                *specs_named(specs_at(taken.root)),
            )),
            files=Matching(wanted=partial(contains, sources)),
        ),
    })


def specs_named(specs: Specs | None) -> FrozenList[Named]:
    if specs is None:
        return FrozenList()
    return FrozenList((
        Named(
            base=Base.ROOT,
            paths=FrozenList((specs.folder,)),
            aspect=Aspect.PRESENCE,
        ),
    ))


def keyings(context: Context) -> FrozenOrderedDict[str, Keying]:
    match context.snapshot:
        case Ok(taken):
            documents = documents_keyed(context, taken=taken)
        case _:
            documents = FrozenOrderedDict[str, Keying]()
    return documents | FrozenOrderedDict({"mode": CORPUS, "parts": PARTS})


def accepted(
    context: Context, *, check: str, judge: Judge
) -> Outcome | Verdict:
    found = applied(context, check=check, judge=judge)
    if isinstance(found, Verdict) or not found.status:
        return found
    return told(context, check=check, outcome=found)


@final
@record
class Standard:
    configuration: Configuration
    drift: Callable[[drift.Snapshot], Result[FrozenList[Issue], Malformed]]
    wanted: Callable[[drift.Snapshot], FrozenList[Wanted]]
    readers: Readers


def sources_of(
    standard: Standard, *, texts: Mapping[str, str]
) -> FrozenOrderedDict[str, Source]:
    return FrozenOrderedDict(
        (file, standard.readers.parse(file, text=text))
        for file, text in texts.items()
        if policy.is_source(standard.configuration, file=file)
    )


def standard_wanted(
    asked: Policy,
    *,
    standard: Standard,
    found: Mapping[str, str],
    records: Records,
) -> FrozenList[Wanted]:
    snapshot = policy.snapshot_of(asked, texts=found, records=records)
    return policy.wanted(
        asked,
        texts=found,
        records=records,
        configured=standard.wanted(snapshot),
    )


def standard_run(
    asked: Policy,
    *,
    standard: Standard,
    found: Mapping[str, str],
    held: Records,
) -> Result[Outcome, Malformed]:
    snapshot = policy.snapshot_of(asked, texts=found, records=held)
    drifted = standard.drift(snapshot)
    if isinstance(drifted, Err):
        return Err(drifted.error)
    readers = standard.readers
    parsed = sources_of(standard, texts=snapshot.project)
    exceptions = policy.exceptions_of(found, records=held)
    judged = policy.Judged(
        drifted=drifted.value,
        parsed=parsed,
        sourced=FrozenList(readers.findings(snapshot, parsed=parsed)),
        suppressed=FrozenList(
            readers.suppressions(
                ExceptedSources(parsed=parsed, exceptions=exceptions)
            )
        ),
    )
    return Ok(policy.run(asked, texts=found, records=held, judged=judged))


def policy_judged(
    asked: Policy,
    *,
    standard: Standard,
    decoders: Decoders,
    found: Mapping[str, str],
) -> Result[Outcome, Malformed]:
    held = staged(
        decoders,
        want=partial(standard_wanted, asked, standard=standard, found=found),
    )
    return standard_run(asked, standard=standard, found=found, held=held)


def policy_outcome(
    root: str, *, asked: Policy, standard: Standard, decoders: Decoders
) -> Result[Outcome, Malformed]:
    found = texts(
        root, paths=policy.paths(asked, exceptions=exceptions_at(root))
    )
    return policy_judged(
        asked, standard=standard, decoders=decoders, found=found
    )


def checked_policy(
    context: Context,
    *,
    standard: Standard,
    decoders: Decoders,
    paths: Sequence[str],
    resolved: Mapping[str, str] | None = None,
) -> Verdict:
    asked = policy.asked(
        standard.configuration,
        standards=Path(context.standards).as_posix(),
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
    context: Context, *, standard: Standard, decoders: Decoders
) -> Verdict:
    paths = listed(context.snapshot, globs=("*",))
    return checked_policy(
        context, standard=standard, decoders=decoders, paths=paths
    )


def fetch(context: Context, *, name: str, pin: PinName) -> Verdict | None:
    pinned = context.pins.version(pin)
    status = captured(
        context,
        argv=("uvx", "-q", "--from", f"{name}-py=={pinned}", name, "--version"),
        output=str(Path(context.logs, f"{name}.version")),
        log=log_of(context, name="workflows"),
    )
    source = f"https://pypi.org/project/{name}-py/{pinned}/"
    if status == NOT_STARTED:
        return NO_UVX
    if status:
        return Verdict(
            status=Failed(
                reason=Reason(text=f"{name} {pinned} not fetched from {source}")
            )
        )
    return None


def linted(context: Context, *, paths: Sequence[str]) -> str | Verdict:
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
    config = Path(context.logs, "actionlint.yaml")
    errors = Path(context.logs, "actionlint.jsonl")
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
            *paths,
        ),
        output=str(errors),
        log=log_of(context, name="workflows"),
    )
    found = errors.read_bytes().decode()
    if workflows.actionlint_failed(status, errors=found):
        return FAILED
    return found


def actionlint(context: Context) -> Verdict:
    paths = listed(context.snapshot, globs=WORKFLOWS)
    found = linted(context, paths=paths) if paths else ""
    if isinstance(found, Verdict):
        return found
    files = texts(
        context.project, paths=listed(context.snapshot, globs=STEP_FILES)
    )
    return ruled(
        context,
        check="workflows",
        judge=lambda: workflows.run(
            found,
            files=files,
            exceptions=exceptions_at(context.project),
            records=known(
                DECODERS, wanted=workflows.wanted(found, files=files)
            ),
        ),
    )


def workflow_keying(context: Context, *, steps: Sequence[str]) -> Keying:
    match context.snapshot:
        case Ok(taken):
            companions = companions_at(
                (f"{taken.prefix}{step}" for step in steps),
                aspect=Aspect.CONTENT,
            )
            return Claims(
                grain=Grain.FILE,
                readings=FrozenList((
                    Body(),
                    Companions(
                        find=lambda: partial(every_file, found=companions)
                    ),
                    EXCEPTED,
                )),
                files=Matching(
                    wanted=partial(contains, FrozenOrderedSet(steps))
                ),
            )
        case _:
            return CORPUS


def workflow(context: Context) -> Check:
    steps = listed(context.snapshot, globs=STEP_FILES)
    return Check(
        name="workflows",
        run=Whole(run=actionlint) if steps else NO_WORKFLOWS,
        checkers=checkers_of(actionlint),
        keying=workflow_keying(context, steps=steps),
        tools=FrozenList(FETCHED.values()),
    )


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parts_of(context: Context, *, folder: str) -> FrozenList[str]:
    text = read(folder, path=CHECKS_TOML)
    loaded = load(
        decode_parts(text) if text is not None else None,
        languages=FrozenList(context.languages),
    )
    return FrozenList(part.path for part in loaded.entries)


def specs_at(folder: str) -> Specs | None:
    text = read(folder, path=CHECKS_TOML)
    match decode_parts(text) if text is not None else None:
        case Ok(PartsFile(specs=Specs() as specs)):
            return specs
        case _:
            return None


def scoped(context: Context, *, taken: Snapshot) -> Scope:
    return scope_of(
        FrozenList(entry.path for entry in taken.worktree),
        prefix=taken.prefix,
        parts=parts_of(context, folder=taken.root),
    )


def owned(scope: Scope, *, entries: Sequence[Entry]) -> FrozenList[Entry]:
    return FrozenList(
        entry for entry in entries if scope.owns(PurePosixPath(entry.path))
    )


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


def link_texts(
    root: str, *, scope: Scope
) -> FrozenOrderedDict[PurePosixPath, str]:
    sources = texts(root, paths=scope.sources)
    return sources | texts(
        root, paths=doc_links.targets(scope, sources=sources)
    )


def linked(root: str, *, scope: Scope) -> Outcome:
    return summarized(
        doc_links.findings(scope, texts=link_texts(root, scope=scope))
    )


def budgeted(root: str, *, scope: Scope) -> Outcome:
    return markdown.budgeted(
        texts(root, paths=scope.sources),
        prefix=scope.prefix,
        specs=specs_at(root),
    )


def defined(root: str, *, scope: Scope) -> Outcome:
    return glossary.run(
        scope, texts=texts(root, paths=glossary.documents(scope))
    )


class ScopeJudge(Protocol):
    @staticmethod
    def __call__(root: str, /, *, scope: Scope) -> Outcome: ...


def scope_judged(
    judge: ScopeJudge, *, root: str, scope: Scope
) -> Result[Outcome, Malformed]:
    return Ok(judge(root, scope=scope))


def documented(context: Context, *, check: str, judge: ScopeJudge) -> Verdict:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return unworked(snapshot.error)
    taken = snapshot.value
    return ruled(
        context,
        check=check,
        judge=partial(
            scope_judged,
            judge,
            root=taken.root,
            scope=scoped(context, taken=taken),
        ),
    )


def tracked(taken: Snapshot) -> FrozenList[Entry]:
    return taken.worktree if tracks_modes(taken.root) else FrozenList()


def modes_of(context: Context, *, taken: Snapshot) -> Result[Modes, GitFailure]:
    scope = scoped(context, taken=taken)
    index = owned(scope, entries=taken.index)
    worktree = owned(scope, entries=tracked(taken))
    staged = shebangs(taken.root, among=index)
    if isinstance(staged, Err):
        return Err(staged.error)
    unstaged = scripts(taken.root, among=worktree)
    if isinstance(unstaged, Err):
        return Err(unstaged.error)
    return Ok(
        Modes(
            index=files(index),
            scripts=FrozenOrderedSet(staged.value),
            worktree=files(worktree),
            worktree_scripts=unstaged.value,
            shebangs=staged.value,
        )
    )


def files(entries: Sequence[Entry]) -> FrozenList[File]:
    return FrozenList(
        File(path=entry.path, blob=f"{entry.mode} {entry.blob}")
        for entry in entries
    )


def executable(context: Context) -> Verdict:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return unworked(snapshot.error)
    taken = snapshot.value
    modes = modes_of(context, taken=taken)
    if isinstance(modes, Err):
        return Verdict(status=Failed(reason=Reason(text=modes.error.message)))
    return ruled(
        context,
        check="mode",
        judge=lambda: Ok(
            script_mode.checked(
                modes.value, exceptions=exceptions_at(taken.root)
            )
        ),
    )


def project_paths(
    context: Context, *, taken: Snapshot
) -> FrozenOrderedDict[str, Language]:
    return FrozenOrderedDict(
        (entry.path, language)
        for entry in project(taken)
        if (language := language_of(entry.path, languages=context.languages))
    )


def declared_coverage(
    paths: Mapping[str, Language],
    *,
    declared: str | None,
    excepted: Exceptions,
    languages: Sequence[Language],
) -> Outcome:
    loaded = load(
        decode_parts(declared) if declared is not None else None,
        languages=languages,
    )
    return coverage(loaded, paths=paths, exceptions=excepted)


def coverage_outcome(context: Context, *, taken: Snapshot) -> Outcome:
    return declared_coverage(
        project_paths(context, taken=taken),
        declared=read(context.project, path=CHECKS_TOML),
        excepted=exceptions_at(context.project),
        languages=FrozenList(context.languages),
    )


def covered(context: Context) -> Verdict:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return unworked(snapshot.error)
    taken = snapshot.value
    return ruled(
        context,
        check="parts",
        judge=lambda: Ok(coverage_outcome(context, taken=taken)),
    )


def duplication(context: Context, *, formats: str) -> Check:
    config = Path(context.standards, "jscpd.json").as_posix()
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
            ))
        ),
        keying=WHOLE_PART,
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
            ))
        ),
        keying=WHOLE_PART,
        tools=FrozenList(("SCC",)),
    )


def logged_text(path: str) -> str:
    found = Path(path)
    return (
        found.read_bytes().decode(errors="replace") if found.is_file() else ""
    )


@final
@record
class Scan:
    config: str
    files: FrozenList[str]
    names_items: bool


type Scans = Callable[[Context], Sequence[Scan] | Verdict]


def written_in(context: Context, *, language: Language) -> FrozenList[str]:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return FrozenList()
    taken = snapshot.value
    return FrozenList(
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
    context: Context, *, report_suffix: str, scan: Scan, selected: Sequence[str]
) -> Result[str, Verdict]:
    output = Path(context.logs, f"ast-grep-{report_suffix}.jsonl")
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
            *scan.files,
        ),
        output=str(output),
        log=log_of(context, name=RULES),
    )
    stop = stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)
    if stop is not None:
        return Err(stop)
    return Ok(logged_text(output.as_posix()))


def ast_grep_report(
    context: Context, *, scans: Sequence[Scan]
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


def item_report(context: Context, *, scans: Sequence[Scan]) -> str | Verdict:
    exceptions = exceptions_at(context.project)
    named = FrozenList(
        replace(
            scan, files=ast_grep.named_files(scan.files, exceptions=exceptions)
        )
        for scan in scans
        if scan.names_items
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
    return reports.error if isinstance(reports, Err) else "".join(reports.value)


def unexcepted(
    rule: str, *, files: Sequence[str], exceptions: Exceptions
) -> FrozenList[str]:
    globs = exceptions.paths(rule)
    return FrozenList(
        path
        for path in files
        if not exceptions.covers(rule, path=path, item=UNNAMED)
        and not any(glob.matches(PurePosixPath(path)) for glob in globs)
    )


def fix_runs(
    scan: Scan, *, exceptions: Exceptions
) -> FrozenOrderedDict[FrozenList[str], FrozenList[str]]:
    kept = FrozenList(
        (
            rule.stem,
            unexcepted(rule.stem, files=scan.files, exceptions=exceptions),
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
    context: Context, *, config: str, rules: Sequence[str], files: Sequence[str]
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
            *files,
        ),
        log=log_of(context, name=RULES),
    )
    return stopped(status, missing=NO_UVX, failure=FAILED, tolerated=1)


def rules_fixed(
    context: Context, *, scans: Sequence[Scan], exceptions: Exceptions
) -> Verdict:
    stops = (
        rewritten(context, config=scan.config, rules=rules, files=files)
        for scan in scans
        for files, rules in fix_runs(scan, exceptions=exceptions).items()
    )
    return next(filter(None, stops), Verdict(status=Passed()))


def tracked_paths(context: Context) -> FrozenList[str]:
    return FrozenList(entry.path for entry in project_entries(context.snapshot))


def standards_ids(scans: Sequence[Scan]) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (head.id, rule.as_posix())
        for scan in scans
        for rule in sorted(Path(scan.config).parent.glob("rules/*.yml"))
        if (head := head_of(skills.text_of(rule))) is not None
    )


def foreign_rules(
    context: Context, *, scans: Sequence[Scan]
) -> FrozenOrderedDict[str, str]:
    own = FrozenOrderedSet(Path(scan.config).resolve() for scan in scans)
    return FrozenOrderedDict(
        (rule, config)
        for rule, config in ast_grep.rules(
            tracked_paths(context)
        ).configs.items()
        if Path(context.project, config).resolve() not in own
    )


def applying(
    context: Context, *, scans: Sequence[Scan], files: Sequence[str]
) -> FrozenList[ProjectRule]:
    suffixes = FrozenOrderedSet(PurePosixPath(path).suffix for path in files)
    return FrozenList(
        ProjectRule(path=rule, config=config, id=head.id)
        for rule, config in foreign_rules(context, scans=scans).items()
        if (head := head_of(text_at(context.project, path=rule))) is not None
        and writes_in(head, suffixes=suffixes)
    )


def reused(
    applied: Sequence[ProjectRule], *, taken: Mapping[str, str]
) -> FrozenList[str]:
    return FrozenList(
        (
            f"{rule.path}: project rule `{rule.id}` reuses the id of the"
            f" standards rule {standard}; fix: give the project rule its"
            " own id"
        )
        for rule in applied
        if (standard := taken.get(rule.id)) is not None
    )


def with_project(
    context: Context, *, scans: Sequence[Scan]
) -> FrozenList[Scan] | Verdict:
    files = FrozenList(
        FrozenOrderedSet(path for scan in scans for path in scan.files)
    )
    applied = applying(context, scans=scans, files=files)
    if clashes := reused(applied, taken=standards_ids(scans)):
        return told(context, check=RULES, outcome=summarized(clashes))
    return FrozenList((
        *scans,
        *(
            Scan(
                config=Path(context.project, config).as_posix(),
                files=files,
                names_items=False,
            )
            for config in FrozenOrderedSet(rule.config for rule in applied)
        ),
    ))


def scanned(context: Context, *, scans: Scans) -> Verdict:
    suites = end_to_end_at(context)
    if suites.problems:
        return told(context, check=RULES, outcome=summarized(suites.problems))
    standard = scans(context)
    if isinstance(standard, Verdict):
        return standard
    found = with_project(context, scans=standard)
    if isinstance(found, Verdict):
        return found
    report = ast_grep_report(context, scans=found)
    if isinstance(report, Verdict):
        return report
    items = item_report(context, scans=found)
    if isinstance(items, Verdict):
        return items
    judged = ast_grep.Scanned(
        report=report,
        files=FrozenList(path for scan in found for path in scan.files),
        rules=FrozenOrderedSet(
            rule.stem
            for scan in found
            for rule in Path(scan.config).parent.glob("rules/*.yml")
        ),
        items=items,
    )
    return ruled(
        context,
        check=RULES,
        judge=lambda: rules_outcome(
            judged,
            exceptions=exceptions_at(context.project),
            records=known(
                DECODERS, wanted=ast_grep.wanted(report, items=items)
            ),
            suites=suites.suites,
        ),
    )


def rules_outcome(
    scanned: ast_grep.Scanned,
    *,
    exceptions: Exceptions,
    records: Records,
    suites: Sequence[EndToEndSuite],
) -> Result[Outcome, Malformed]:
    matched = ast_grep.named(
        scanned.report, items=scanned.items, records=records
    )
    if isinstance(matched, Err):
        return Err(matched.error)
    return Ok(
        ast_grep.judged(
            started(matched.value, suites=suites),
            scanned=scanned,
            exceptions=exceptions,
        )
    )


def ruled_files(context: Context) -> ast_grep.Rules:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return ast_grep.rules(())
    taken = snapshot.value
    scope = scoped(context, taken=taken)
    return ast_grep.rules(
        FrozenList(
            entry.path.removeprefix(taken.prefix)
            for entry in owned(scope, entries=taken.worktree)
            if entry.path.startswith(taken.prefix)
        )
    )


def failing(
    context: Context, *, config: str, rules: Sequence[str]
) -> Result[str | None, Verdict]:
    ids = "|".join(escape(PurePosixPath(rule).stem) for rule in rules)
    status = appended(
        context,
        argv=(
            *ast_grep_cli(context),
            "test",
            "--config",
            config,
            "--skip-snapshot-tests",
            "--filter",
            f"^(?:{ids})$",
        ),
        log=log_of(context, name=RULE_CASES),
        cwd=context.project,
    )
    if status == NOT_STARTED:
        return Err(NO_UVX)
    return Ok(config if status else None)


def unguided_rules(
    context: Context, *, selected: Sequence[str]
) -> FrozenOrderedDict[str, Unguided]:
    return FrozenOrderedDict(
        (rule, guide)
        for rule in selected
        if (guide := skills.rule_guide(Path(context.project, rule))) is not None
    )


def cased(context: Context, *, selected: Sequence[str]) -> Verdict:
    configs = ruled_files(context).configs
    grouped = FrozenOrderedDict(
        (
            config,
            FrozenList(
                rule for rule in selected if configs.get(rule) == config
            ),
        )
        for config in FrozenOrderedSet(configs.get(rule) for rule in selected)
        if config is not None
    )
    found = collected(
        failing(context, config=config, rules=rules)
        for config, rules in grouped.items()
    )
    if isinstance(found, Err):
        return found.error
    unguided = unguided_rules(context, selected=selected)
    lines = FrozenList(
        unguided_line(path, rule=PurePosixPath(path).stem, guide=guide)
        for path, guide in unguided.items()
    )
    with Path(log_of(context, name=RULE_CASES)).open("ab") as log:
        _ = log.write("".join(f"{line}\n" for line in lines).encode())
    failed = FrozenList(config for config in found.value if config is not None)
    if not failed and not unguided:
        return Verdict(status=Passed())
    return Verdict(
        status=Failed(),
        passed=FrozenList(
            rule
            for config, rules in grouped.items()
            if config not in failed
            for rule in rules
            if rule not in unguided
        ),
    )


def case_companions(
    file: tree.File, *, prefix: str, reads: Mapping[str, Sequence[str]]
) -> FrozenList[Companion]:
    return companions_at(
        (
            f"{prefix}{path}"
            for path in reads.get(str(file.path).removeprefix(prefix), ())
        ),
        aspect=Aspect.CONTENT,
    )


def cases_keying(context: Context, *, found: ast_grep.Rules) -> Keying:
    match context.snapshot:
        case Ok(taken):
            finder = partial(
                case_companions, prefix=taken.prefix, reads=found.reads
            )
            return Claims(
                grain=Grain.FILE,
                readings=FrozenList((Body(), Companions(find=lambda: finder))),
                files=Matching(
                    wanted=partial(contains, FrozenOrderedSet(found.configs))
                ),
            )
        case _:
            return CORPUS


def rule_cases(context: Context) -> FrozenList[Check]:
    found = ruled_files(context)
    rules = FrozenList(found.configs)
    if not rules:
        return FrozenList()
    return FrozenList((
        Check(
            name=RULE_CASES,
            run=Whole(run=partial(cased, selected=rules)),
            checkers=checkers_of(cased),
            keying=cases_keying(context, found=found),
            tools=FrozenList(("AST_GREP",)),
        ),
    ))


def skills_taught(
    context: Context, *, loaders: Mapping[str, Loader]
) -> skills.Taught:
    return skills.taught(
        context.project,
        standards=context.standards,
        loaders=loaders,
        exceptions=exceptions_at(context.project),
        paths=tracked_paths(context),
    )


def skills_drifted(
    context: Context, *, loaders: Mapping[str, Loader]
) -> Verdict:
    snapshot = context.snapshot
    if isinstance(snapshot, Err):
        return unworked(snapshot.error)
    committed = skills.committed(
        context.project,
        paths=FrozenList(entry.path for entry in project(snapshot.value)),
    )
    found = skills_taught(context, loaders=loaders)
    return ruled(
        context,
        check=SKILLS,
        judge=partial(
            skills_judged, found, context=context, committed=committed
        ),
    )


def skills_judged(
    found: skills.Taught,
    *,
    context: Context,
    committed: Mapping[PurePosixPath, str],
) -> Result[Outcome, Malformed]:
    match texts := skills.wanted(found, context=context):
        case Ok(wanted):
            return Ok(drifted(wanted, committed=committed))
        case _:
            return Err(texts.error)


def skill_reads(
    context: Context, *, root: str, loaders: Mapping[str, Loader]
) -> Locate:
    inside = Path(root).resolve()
    reads = skills_taught(context, loaders=loaders).reads
    return partial(
        every_file,
        found=companions_at(
            (
                path.resolve().relative_to(inside).as_posix()
                for path in reads
                if path.resolve().is_relative_to(inside)
            ),
            aspect=Aspect.CONTENT,
        ),
    )


def skill_subject(path: str) -> bool:
    return path == CHECKS_TOML or generated(PurePosixPath(path))


def skills_keying(context: Context, *, loaders: Mapping[str, Loader]) -> Keying:
    match context.snapshot:
        case Ok(taken):
            return Claims(
                grain=Grain.FILE,
                readings=FrozenList((
                    Body(),
                    Companions(
                        find=partial(
                            skill_reads,
                            context,
                            root=taken.root,
                            loaders=loaders,
                        )
                    ),
                    EXCEPTIONS_TABLE,
                )),
                files=Matching(wanted=skill_subject),
            )
        case _:
            return CORPUS


def skills_check(context: Context, *, loaders: Mapping[str, Loader]) -> Check:
    return Check(
        name=SKILLS,
        run=worktree_step(
            context, step=partial(skills_drifted, loaders=loaders)
        ),
        checkers=checkers_of(skills_drifted),
        keying=skills_keying(context, loaders=loaders),
        tools=FrozenList(
            formatter.pin
            for formatter in skills_taught(context, loaders=loaders).formatters
        ),
    )


def piped(
    context: Context, *, argv: Sequence[str], text: str
) -> Result[str, Malformed]:
    finished = context.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=context.project,
            env=context.environment,
            stdin=text.encode(),
        )
    )
    if finished.status:
        shown = " ".join(argv)
        told = finished.stderr.decode(errors="replace").strip()
        fix = "fix: make the formatter run"
        message = f"`{shown}` exited {finished.status}: {told}; {fix}"
        return Err(Malformed(message=message))
    return Ok(finished.stdout.decode())


def into(
    context: Context, *, check: str, name: str, argv: Sequence[str]
) -> int:
    output = str(Path(context.logs, name))
    return captured(
        context, argv=argv, output=output, log=log_of(context, name=check)
    )


def shipped_standards(
    configuration: Configuration, *, standards: str
) -> FrozenList[str]:
    home = configuration.home or standards
    return FrozenList(
        Path(home, path).as_posix()
        for path in (*configuration.standards, *configuration.rule_folders)
    )


def repository_checks(
    context: Context,
    *,
    policy: WholeStep,
    scan: WholeStep,
    rule_reads: Sequence[Reading] = (),
    shipped: Sequence[str] = (),
) -> FrozenList[Check]:
    worktree_checks = FrozenOrderedDict[str, WholeStep]({
        "doc-links": partial(documented, check="doc-links", judge=linked),
        "glossary": partial(documented, check="glossary", judge=defined),
        "markdown": partial(documented, check="markdown", judge=budgeted),
        "mode": executable,
        "parts": covered,
    })
    keyed = keyings(context)
    return FrozenList((
        Check(
            name="exceptions",
            run=Whole(run=policy),
            checkers=checkers_of(policy),
            keying=WHOLE_PART,
            shipped=FrozenList(shipped),
        ),
        Check(
            name=RULES,
            run=Whole(run=scan),
            checkers=checkers_of(scan),
            keying=rules_keying(context, reads=rule_reads),
            tools=FrozenList(("AST_GREP",)),
        ),
        workflow(context),
        *rule_cases(context),
        *(
            Check(
                name=check,
                run=worktree_step(context, step=step),
                checkers=checkers_of(step),
                keying=keyed.get(check, CORPUS),
            )
            for check, step in worktree_checks.items()
        ),
        skills_check(context, loaders=languages()),
    ))


def manifest(name: str) -> FrozenList[Reading]:
    return FrozenList((table(name),))
