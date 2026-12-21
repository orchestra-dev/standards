from itertools import pairwise
from pathlib import Path, PurePosixPath
from re import fullmatch
from stat import S_ISREG
from typing import Final, NewType, TypedDict, assert_never, final
lazy from collections.abc import Iterable, Iterator

import std.files
from pygit2 import Blob, Commit, GitError, Oid, Tree
from pygit2.enums import FileMode
from std.codec import Json, Toml, TomlValue
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.files import FileKind, file_kind
from std.record import error, record
from std.result import Err, Ok, Result, catching, raised
from std.runtime import run
lazy from std.schema import Malformed

from checks.base.exceptions import BASELINE, EXCEPTIONS, load
from checks.base.stale import issue_line
from checks.plan.baselines import (
    Declaration,
    Direction,
    at,
    key_name,
    relaxed,
    removed,
)
from checks.plan.command_checks import CHECKS_TOML, GLOB, relative_path
from checks.rules.docs.doc_links import anchors, heading_text, markdown
from checks.runtime.git import prefix_of, repository, top
from checks.runtime.schemas import decode_exceptions
lazy from checks.base.exceptions import (
    BaselineRationale,
    ExceptionEntry,
    Exceptions,
)
lazy from checks.plan.baselines import Change, Values
lazy from checks.plan.host import Shell
lazy from checks.runtime.git import Repository

SHA: Final = r"[0-9a-f]{40}"
EMPTY_COMMIT: Final = "0" * 40
PathText = NewType("PathText", str)


@final
@error
class BaselineError(Exception):
    message: str


@final
@record
class Fields:
    path: PathText
    select: FrozenList[str]
    direction: Direction
    identity: str = ""


class BaselineDocument(TypedDict, total=False, extra_items=TomlValue):
    baseline: FrozenList[Fields]


@final
@record(unknown="ignore")
class MergeGroup:
    base_sha: str
    head_sha: str


@final
@record(unknown="ignore")
class QueueEvent:
    merge_group: MergeGroup


@final
@record(unknown="ignore")
class PushEvent:
    before: str
    after: str


@final
class Trees:
    def __init__(
        self,
        head: Tree,
        *,
        base: Tree | None,
        prefix: PurePosixPath,
    ) -> None:
        self.head: Tree = head
        self.base: Tree | None = base
        self.prefix: PurePosixPath = prefix


def parsed[T](result: Result[T, Malformed], *, source: str) -> T:
    match result:
        case Err(error):
            raise BaselineError(
                message=f"{source}: {error.message}; fix: correct the data there"
            )
        case Ok(found):
            return found
        case _:
            assert_never(result)


@catching(KeyError)
def at_path(tree: Tree, *, path: PurePosixPath) -> Blob | Tree | Commit:
    return tree / path.as_posix()


def file(tree: Tree | None, *, path: PurePosixPath) -> Blob | None:
    if tree is None:
        return None
    match at_path(tree, path=path):
        case Err():
            return None
        case Ok(Blob() as blob) if blob.filemode in {
            FileMode.BLOB,
            FileMode.BLOB_EXECUTABLE,
        }:
            return blob
        case _:
            raise BaselineError(
                message=f"{path}: expected a regular Git file; fix: commit the file at that path"
            )


def read(tree: Tree | None, *, path: PurePosixPath) -> str | None:
    blob = file(tree, path=path)
    return blob.data.decode() if blob is not None else None


def selection_problem(fields: Fields) -> str:
    if (
        not fields.select
        or not all(fields.select)
        or fields.select.count("*") > 1
        or next(reversed(fields.select), None) == "*"
    ):
        return f"invalid baseline selector {fields.select}; fix: give the TOML key segments, with at most one wildcard for rows"
    if fields.identity and "*" not in fields.select:
        return "baseline identity has no wildcard; fix: add a wildcard to select rows, or remove the identity"
    return ""


def declaration(fields: Fields) -> Declaration:
    path = relative_path(fields.path)
    problem = (
        selection_problem(fields)
        if path and path.suffix == ".toml" and not GLOB.search(fields.path)
        else f"invalid baseline file {fields.path!r}; fix: name one TOML file by its project-relative path"
    )
    if problem or path is None:
        raise BaselineError(message=f"{CHECKS_TOML}: {problem}")
    return Declaration(
        path=path,
        select=fields.select,
        direction=fields.direction,
        identity=fields.identity,
    )


def declarations(text: str | None) -> FrozenOrderedSet[Declaration]:
    if text is None:
        return FrozenOrderedSet()
    decoded = parsed(
        Toml(BaselineDocument).parse(text), source=str(CHECKS_TOML)
    )
    entries = FrozenList(
        declaration(row) for row in decoded.get("baseline", ())
    )
    selectors = FrozenOrderedSet(
        (entry.path, entry.select) for entry in entries
    )
    if len(selectors) != len(entries):
        raise BaselineError(
            message=f"{CHECKS_TOML}: repeated baseline selector; fix: declare each file and selector once"
        )
    return FrozenOrderedSet(entries)


def first_parent(repo: Repository, *, head: Commit) -> str | None:
    sha = next((str(oid) for oid in head.parent_ids), None)
    if sha is None and repo.is_shallow:
        raise BaselineError(
            message="the candidate's parent is unavailable in the shallow checkout; fix: fetch its first parent before verifying"
        )
    return sha


def accepted_sha(shell: Shell, *, head: Commit, repo: Repository) -> str | None:
    event = shell.environment.get("GITHUB_EVENT_NAME")
    if shell.environment.get("GITHUB_ACTIONS") != "true" or event not in {
        "merge_group",
        "push",
    }:
        return first_parent(repo, head=head)
    if not (event_path := shell.environment.get("GITHUB_EVENT_PATH")):
        raise BaselineError(
            message="missing GITHUB_EVENT_PATH; fix: verify in the GitHub Actions checkout"
        )
    raw = raised(run((Path(event_path) >> std.files.read(bytes)), core_limit=1))
    payload = raw.decode()
    if event == "merge_group":
        group = parsed(
            Json(QueueEvent).parse(payload), source="GitHub event"
        ).merge_group
        base, candidate = group.base_sha, group.head_sha
    else:
        push = parsed(Json(PushEvent).parse(payload), source="GitHub event")
        base, candidate = push.before, push.after
    if problem := revision_problem(
        base, candidate=candidate, head=head, shell=shell
    ):
        raise BaselineError(message=problem)
    return base if base != EMPTY_COMMIT else None


def revision_problem(
    base: str,
    *,
    candidate: str,
    head: Commit,
    shell: Shell,
) -> str:
    if candidate != str(head.id) or candidate != shell.environment.get(
        "GITHUB_SHA"
    ):
        return f"event candidate {candidate} differs from the checkout; fix: verify the event's commit"
    if not fullmatch(SHA, base) or (
        shell.environment.get("GITHUB_EVENT_NAME") == "merge_group"
        and base in {candidate, EMPTY_COMMIT}
    ):
        return "the event has no valid accepted base; fix: verify with the GitHub event for this checkout"
    return ""


@catching(GitError, KeyError, ValueError)
def base_commit(repo: Repository, *, sha: str) -> Commit | None:
    match repo.get(Oid(hex=sha)):
        case None:
            return None
        case found:
            pass
    commit = found.peel(Commit)
    return commit if commit.id == found.id else None


def base_tree(repo: Repository, *, sha: str | None) -> Tree | None:
    if sha is None:
        return None
    match base_commit(repo, sha=sha):
        case Ok(Commit() as commit):
            return commit.tree
        case _:
            raise BaselineError(
                message=f"accepted base {sha} is unavailable; fix: fetch the accepted base commit before verifying"
            )


def values(tree: Tree | None, *, trees: Trees, entry: Declaration) -> Values:
    path = trees.prefix / entry.path
    text = read(tree, path=path)
    if text is None:
        return FrozenOrderedDict()
    document = parsed(Toml.parse(text), source=str(path))
    selected = at(document, declaration=entry, key=FrozenList())
    return parsed(selected, source=str(path))


def baseline_entries(exceptions: Exceptions) -> Iterator[ExceptionEntry]:
    return (entry for entry in exceptions.entries if entry.rule == BASELINE)


def exceptions(tree: Tree | None, *, prefix: PurePosixPath) -> Exceptions:
    text = read(tree, path=prefix / EXCEPTIONS)
    return load(decode_exceptions(text) if text is not None else None)


def table_rows(text: str) -> Iterator[str]:
    tokens = markdown().enable("table").parse(text)
    return (
        heading_text(contents.children or ())
        for (row, cell), (_, contents) in pairwise(pairwise(tokens))
        if row.type == "tr_open" and cell.type == "td_open"
    )


def supported(rationale: BaselineRationale, *, trees: Trees) -> bool:
    path = relative_path(rationale.document)
    if not path or not path.parts:
        return False
    text = read(trees.head, path=trees.prefix / path)
    return text is not None and (
        rationale.row in anchors(text) or rationale.row in table_rows(text)
    )


def exception_problems(entry: ExceptionEntry, *, trees: Trees) -> Iterator[str]:
    path = str(entry.path)
    if GLOB.search(path):
        yield f"{EXCEPTIONS} ({path}): baseline exceptions need one exact path; fix: name the baseline TOML file"
    if (
        (allowance := entry.allowance)
        and (reference := allowance.rationale)
        and not supported(reference, trees=trees)
    ):
        yield (
            f"{EXCEPTIONS} ({path}): rationale row `{reference.row}` is missing"
            f" from `{reference.document}`; fix: cite an existing heading anchor or table row's first cell"
        )


def allows(entry: ExceptionEntry, *, change: Change) -> bool:
    allowance = entry.allowance
    return (
        allowance is not None
        and str(entry.path) == change.path.as_posix()
        and allowance.key == change.key
        and allowance.before == change.before
        and allowance.after == change.after
    )


def changes(
    entry: Declaration,
    *,
    trees: Trees,
    allowances: Iterable[ExceptionEntry],
) -> Iterator[str]:
    before = values(trees.base, trees=trees, entry=entry)
    after = values(trees.head, trees=trees, entry=entry)
    if not after:
        yield f"{entry.path}: selector `{key_name(entry.select)}` selects no baseline values; fix: restore the file and its selected values"
        return
    yield from (
        f"{entry.path}: removed baseline key `{key_name(key)}`; fix: restore it"
        for key in removed(before, after=after)
    )
    yield from (
        f"{entry.path}: baseline key `{key_name(change.key)}` moved from {change.before} to {change.after}; fix: keep it at {change.before} or move it in the declared direction, or add an exact `baseline` allowance in {EXCEPTIONS}"
        for change in relaxed(entry, before=before, after=after)
        if not any(allows(allowance, change=change) for allowance in allowances)
    )


def compared(trees: Trees, *, root: Path) -> Iterator[str]:
    path = trees.prefix / CHECKS_TOML
    before = declarations(read(trees.base, path=path))
    after = declarations(read(trees.head, path=path))
    yield from (
        f"{CHECKS_TOML}: removed or changed the baseline declaration for {entry.path} (`{key_name(entry.select)}`); fix: restore the accepted declaration"
        for entry in before - after
    )
    if not after:
        yield from uncommitted_declarations(root / trees.prefix)
        return
    yield from candidate_inputs(trees, root=root, declarations=after)
    old = exceptions(trees.base, prefix=trees.prefix)
    candidate = exceptions(trees.head, prefix=trees.prefix)
    yield from map(issue_line, candidate.problems)
    earlier = FrozenOrderedSet(
        (entry.path, entry.allowance) for entry in baseline_entries(old)
    )
    entries = FrozenList(
        (entry, FrozenList(exception_problems(entry, trees=trees)))
        for entry in baseline_entries(candidate)
    )
    yield from (line for _, problems in entries for line in problems)
    fresh = FrozenList(
        entry
        for entry, problems in entries
        if not problems and (entry.path, entry.allowance) not in earlier
    )
    yield from (
        problem
        for entry in after
        for problem in changes(entry, trees=trees, allowances=fresh)
    )


def same_file(root: Path, *, tree: Tree, path: PurePosixPath) -> bool:
    candidate = file(tree, path=path)
    current = root / path
    match result := run(
        current >> std.files.file_stat(follow_symlinks=False), core_limit=1
    ):
        case Err(FileNotFoundError() | NotADirectoryError()):
            return candidate is None
        case Ok(info):
            return (
                candidate is not None
                and S_ISREG(info.st_mode)
                and raised(
                    run((current >> std.files.read(bytes)), core_limit=1)
                )
                == candidate.data
            )
        case Err(problem):
            raise problem
        case _:
            assert_never(result)


def candidate_inputs(
    trees: Trees,
    *,
    root: Path,
    declarations: Iterable[Declaration],
) -> Iterator[str]:
    paths = FrozenOrderedSet((
        CHECKS_TOML,
        EXCEPTIONS,
        *(entry.path for entry in declarations),
    ))
    return (
        f"{path}: worktree differs from the Git candidate; fix: commit the baseline input before verifying"
        for path in paths
        if not same_file(root, tree=trees.head, path=trees.prefix / path)
    )


def uncommitted_declarations(folder: Path) -> FrozenList[str]:
    config = folder / CHECKS_TOML
    match result := run(config >> file_kind, core_limit=1):
        case Ok(FileKind.REGULAR):
            contents = raised(
                run((config >> std.files.read(bytes)), core_limit=1)
            )
            return uncommitted_problem(contents.decode())
        case Err(FileNotFoundError() | NotADirectoryError()) | Ok():
            return FrozenList()
        case Err(problem):
            raise problem
        case _:
            assert_never(result)


def uncommitted_problem(text: str) -> FrozenList[str]:
    if declarations(text):
        return FrozenList((
            "checks.toml: baseline comparison needs a committed candidate; fix: commit the baseline declarations and values",
        ))
    return FrozenList()


@catching(BaselineError, GitError, KeyError, OSError, UnicodeError, ValueError)
def checked(shell: Shell) -> FrozenList[str]:
    match opened := repository(shell.folder):
        case Err():
            return uncommitted_declarations(shell.folder)
        case Ok(repo) if repo.head_is_unborn:
            return uncommitted_declarations(shell.folder)
        case _:
            repo = opened.value
    head = repo.head.peel(Commit)
    root = top(repo)
    prefix = PurePosixPath(prefix_of(root, directory=shell.folder))
    base = base_tree(repo, sha=accepted_sha(shell, head=head, repo=repo))
    trees = Trees(head.tree, base=base, prefix=prefix)
    return FrozenList(compared(trees, root=root))


def problems(shell: Shell) -> FrozenList[str]:
    match result := checked(shell):
        case Ok(found):
            return found
        case Err(BaselineError(message=message)):
            return FrozenList((message,))
        case _:
            return FrozenList((
                f"unable to read the Git baseline inputs ({result.error}); fix: check out the candidate and fetch its accepted base",
            ))
