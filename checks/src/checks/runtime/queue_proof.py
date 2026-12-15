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
from std.result import Err
lazy from pygit2 import IndexEntry, Oid
lazy from std.collections import OrderedSequence

from checks.runtime.git import repository
from checks.runtime.keying import Input, input_digest
from checks.runtime.notes import ORIGIN
from checks.runtime.outcome_plan import clean_commit
lazy from checks.runtime.git import Repository
lazy from checks.runtime.shell import Shell

RUNS_REF: Final = "refs/notes/librarian-runs"
PROOF_SLOTS: Final = 64
PROOF_VERSION: Final = "standards queue proof v1"
RECORDER: Final = Signature("Standards", "checks@standards.invalid")


class ProofMode(Enum):
    PUBLISH = auto()
    REUSE = auto()


@final
@stateful
class Proof:
    remote: SnapshotRemote
    refs: FrozenOrderedDict[str, Oid]
    ref: str
    message: str
    number: int


def pr_number(shell: Shell, *, mode: ProofMode) -> int | None:
    try:
        scope = outcome_scope(shell.environment)
    except ValueError:
        return None
    if scope is None:
        return None
    if mode is ProofMode.PUBLISH:
        return scope.number
    match scope.included:
        case [number]:
            return number
        case _:
            return None


def linked_entries(index: Iterable[IndexEntry]) -> bool:
    return any(item.mode in {FileMode.LINK, FileMode.COMMIT} for item in index)


def checked_commit(shell: Shell, *, repo: Repository) -> Commit | None:
    if shell.home.resolve() != Path(shell.folder).resolve():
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
    try:
        return candidate(shell, number=number, inputs=inputs, mode=mode)
    except GitError, KeyError, OSError, ValueError:
        return None


def candidate(
    shell: Shell,
    *,
    number: int,
    inputs: OrderedSequence[Input],
    mode: ProofMode,
) -> Proof | None:
    opened = repository(shell.folder)
    if isinstance(opened, Err):
        return None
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
    refs = remote.refs(MAIN_REF, MAIN_BACKUP, pr_ref(number), RUNS_REF, ref)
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
    repo: Repository, *, head: Commit, mode: ProofMode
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


def reused(proof: Proof) -> bool:
    try:
        match proof.remote.fetch_tips(
            (proof.refs.get(proof.ref),),
            at=proof.refs,
            watching=FrozenList(proof.refs),
        ):
            case [tip]:
                found = proof.remote.repository.get(tip)
                return (
                    found is not None
                    and found.peel(Commit).message == proof.message
                )
            case _:
                return False
    except GitError, KeyError, OSError, ValueError:
        return False


def exact_sources(proof: Proof, *, shell: Shell) -> bool:
    scope = outcome_scope(shell.environment)
    if scope is None:
        return False
    references = proof.remote.repository.references
    main, pull = scope.source_refs()
    expected = (
        (main, MAIN_REF),
        (pull, pr_ref(proof.number)),
        (RUNS_REF, RUNS_REF),
    )
    return all(
        (reference.target if (reference := references.get(local)) else None)
        == proof.refs.get(origin)
        for local, origin in expected
    )


def published(proof: Proof) -> bool:
    repo = proof.remote.repository
    try:
        tree = repo.TreeBuilder().write()
        commit = repo.create_commit(
            None, RECORDER, RECORDER, proof.message, tree, []
        )
        return proof.remote.replace_refs(
            at=proof.refs, updates=FrozenOrderedDict.of({proof.ref: commit})
        )
    except GitError, KeyError, OSError, ValueError:
        return False
