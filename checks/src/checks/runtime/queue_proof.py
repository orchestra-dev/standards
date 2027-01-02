from enum import Enum, auto
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterable

from librarian.shell.outcome_scope import OUTCOME_SCOPE, outcome_scope
from librarian.shell.results import Results
from pygit2 import Commit, GitError
from pygit2.enums import FileMode
from std import effect, runtime
from std.collections import FrozenList, FrozenOrderedDict
from std.effect import do
from std.record import amend, stateful, to
from std.result import Err, Ok, catching, raised, value
lazy from librarian.shell.results import VerificationSnapshot
lazy from pygit2 import IndexEntry, Repository
lazy from std.collections import OrderedSequence
lazy from std.effect import Effect, Environment, Steps

from checks.runtime.git import repository
from checks.runtime.keying import Input, input_digest
from checks.runtime.notes import ORIGIN
from checks.runtime.outcome_plan import clean_commit
lazy from checks.plan.host import Shell

PROOF_SLOTS: Final = 64
PROOF_VERSION: Final = "standards queue proof v2"


class ProofMode(Enum):
    PUBLISH = auto()
    REUSE = auto()
    QUEUE = auto()


@stateful
class Proof:
    snapshot: VerificationSnapshot
    message: str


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
    results = Results(
        repository=repo, remote=ORIGIN, environment=shell.environment
    )
    reading = results.snapshot(
        number=number, channel="standards-queue", slot=number % PROOF_SLOTS
    )
    snapshot = raised(reading > runtime.run(core_limit=1))
    if snapshot is None:
        return None
    facts = FrozenList(
        Input("tree", "HEAD", str(head.tree_id)),
        Input("pull-request", str(number), str(source.id)),
        *inputs,
        *(
            Input("ref", name, version)
            for name, version in snapshot.versions.items()
        ),
    )
    return Proof(
        snapshot=snapshot,
        message=f"{PROOF_VERSION}\n{input_digest(facts)}\n",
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
    return amend(
        shell,
        to(
            Shell,
            environment=shell.environment
            | FrozenOrderedDict.of({OUTCOME_SCOPE: f"merge/{number}"}),
        ),
    )


@effect.catching(GitError, KeyError, ValueError)
@do
def reused(proof: Proof) -> Steps[bool, OSError, Environment]:
    saved = yield from proof.snapshot.proof()
    return saved == proof.message


@effect.catching(GitError, KeyError, ValueError)
def published(proof: Proof) -> Effect[bool, OSError, Environment]:
    return proof.snapshot.publish(proof.message)
