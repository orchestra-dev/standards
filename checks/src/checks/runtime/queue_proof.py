from dataclasses import replace
from enum import Enum, auto
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Iterable

from librarian.shell.infrastructure.notes import OUTCOME_SCOPE, outcome_scope
from librarian.shell.infrastructure.outcome_notes.transport import (
    MAIN_BACKUP,
    MAIN_REF,
    SnapshotRemote,
    pr_ref,
)
from pygit2 import Commit, GitError, Signature
from pygit2.enums import FileMode
from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful
from std.result import Err, Ok, catching, value
lazy from pygit2 import IndexEntry, Oid, Repository
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.runtime.git import repository
from checks.runtime.keying import Input, input_digest
from checks.runtime.notes import ORIGIN
from checks.runtime.outcome_plan import clean_commit
lazy from checks.runtime.shell import Shell

RUNS_REF: Final = "refs/notes/librarian-runs"
REJECTIONS: Final = "refs/notes/librarian-read-rejections"
PROOF_SLOTS: Final = 64
PROOF_VERSION: Final = "standards queue proof v2"
RECORDER: Final = Signature("Standards", "checks@standards.invalid")


class ProofMode(Enum):
    PUBLISH = auto()
    REUSE = auto()
    QUEUE = auto()


@final
@stateful
class Proof:
    remote: SnapshotRemote
    refs: OrderedMapping[str, Oid]
    ref: str
    message: str
    number: int


def pr_number(shell: Shell, *, mode: ProofMode) -> int | None:
    scope = value(
        catching(ValueError)(outcome_scope)(shell.environment) | Ok(None)
    )
    if scope is None:
        return None
    if mode is ProofMode.PUBLISH:
        return scope.number
    return next(iter(scope.included)) if len(scope.included) == 1 else None


def linked_entries(index: Iterable[IndexEntry]) -> bool:
    return any(item.mode in {FileMode.LINK, FileMode.COMMIT} for item in index)


def checked_commit(shell: Shell, *, repo: Repository) -> Commit | None:
    home: Path = shell.home
    folder: Path = shell.folder
    if home.resolve() != folder.resolve():
        return None
    head = repo.head.peel(Commit)
    if not clean_commit(shell, commit=str(head.id)) or linked_entries(
        repo.index
    ):
        return None
    return head


def proof_at(
    shell: Shell,
    *,
    number: int,
    inputs: OrderedSequence[Input],
    mode: ProofMode,
) -> Proof | None:
    if mode is ProofMode.QUEUE:
        return candidate(shell, number=number, inputs=inputs, mode=mode)
    found = catching(GitError, KeyError, OSError, ValueError)(candidate)(
        shell, number=number, inputs=inputs, mode=mode
    )
    return value(found | Ok(None))


def candidate(
    shell: Shell,
    *,
    number: int,
    inputs: OrderedSequence[Input],
    mode: ProofMode,
) -> Proof | None:
    match repository(shell.folder):
        case Err():
            return None
        case opened:
            repo = opened.value
    head = checked_commit(shell, repo=repo)
    if head is None:
        return None
    source = source_at(repo, head=head, mode=mode)
    if source is None or source.tree_id != head.tree_id:
        return None
    remote = SnapshotRemote(
        repository=repo, remote=ORIGIN, environment=shell.environment
    )
    ref = f"refs/notes/standards-queue-proof/{number % PROOF_SLOTS}"
    refs = remote.refs(
        MAIN_REF, MAIN_BACKUP, pr_ref(number), RUNS_REF, REJECTIONS, ref
    )
    if (
        MAIN_BACKUP in refs
        or MAIN_REF not in refs
        or pr_ref(number) not in refs
    ):
        return None
    facts = FrozenList((
        Input("tree", "HEAD", str(head.tree_id)),
        Input("pull-request", str(number), str(source.id)),
        *inputs,
        *(
            Input("ref", name, str(tip))
            for name, tip in sorted(refs.items())
            if name != ref
        ),
    ))
    return Proof(
        remote=remote,
        refs=refs,
        ref=ref,
        message=f"{PROOF_VERSION}\n{input_digest(facts)}\n",
        number=number,
    )


def source_at(
    repo: Repository,
    *,
    head: Commit,
    mode: ProofMode,
) -> Commit | None:
    if mode is ProofMode.PUBLISH:
        return head
    match head.parent_ids:
        case [_, source]:
            found = repo.get(source)
            return found.peel(Commit) if found is not None else None
        case _:
            return None


def read_only(shell: Shell, *, number: int) -> Shell:
    return replace(
        shell,
        environment=shell.environment
        | FrozenOrderedDict.of({OUTCOME_SCOPE: f"merge/{number}"}),
    )


@catching(GitError, KeyError, OSError, ValueError)
def reused(proof: Proof) -> bool:
    match proof.remote.fetch_tips(
        (proof.refs.get(proof.ref),),
        at=proof.refs,
        watching=FrozenList(proof.refs),
    ):
        case [tip]:
            match proof.remote.repository.get(tip):
                case None:
                    raise KeyError(str(tip))
                case found:
                    return found.peel(Commit).message == proof.message
        case []:
            return False
        case _:
            message = "queue proof refs changed during the read"
            raise OSError(message)


def same_notes(proof: Proof, *, ref: str) -> bool:
    repo = proof.remote.repository
    match repo.references.get(ref), proof.refs.get(ref):
        case None, None:
            return True
        case (None, _) | (_, None):
            return False
        case local, expected:
            remote = repo.get(expected)
            return (
                remote is not None
                and local.peel(Commit).tree_id == remote.peel(Commit).tree_id
            )


def exact_sources(proof: Proof, *, shell: Shell) -> bool:
    scope = outcome_scope(shell.environment)
    if scope is None:
        return False
    references = proof.remote.repository.references
    main, pull = scope.source_refs()
    expected = (
        (main, MAIN_REF),
        (pull, pr_ref(proof.number)),
    )
    return all(
        same_notes(proof, ref=ref) for ref in (RUNS_REF, REJECTIONS)
    ) and all(
        (reference.target if (reference := references.get(local)) else None)
        == proof.refs.get(origin)
        for local, origin in expected
    )


def proof_commit(repo: Repository, *, message: str) -> Oid:
    tree = repo.TreeBuilder().write()
    return repo.create_commit(None, RECORDER, RECORDER, message, tree, [])


@catching(GitError, KeyError, OSError, ValueError)
def published(proof: Proof) -> bool:
    commit = proof_commit(proof.remote.repository, message=proof.message)
    return proof.remote.replace_refs(
        at=proof.refs, updates=FrozenOrderedDict.of({proof.ref: commit})
    )
