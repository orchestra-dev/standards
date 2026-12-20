from pathlib import Path

import pygit2
from pygit2.enums import ResetMode
from std.collections import FrozenList

from checks.runtime.queue_proof import (
    RUNS_REF,
    ProofMode,
    exact_sources,
    proof_at,
)
from tests.queue_data import (
    MAIN,
    PARTS,
    PR,
    SIGNER,
    QueueCase,
    grouped,
    origin_for,
    topic,
    verify_at,
)


def test_publication_checks_note_contents_after_a_merge_of_identical_runs(
    tmp_path: Path,
) -> None:
    project = topic(tmp_path, parts=PARTS)
    fresh, head = grouped(project, scenario=QueueCase.UNPROVEN)
    repo = pygit2.Repository(fresh)
    repo.reset(head, ResetMode.HARD)
    origin = origin_for(fresh)
    _ = origin.references.create(RUNS_REF, head)
    supplied = verify_at(fresh, scope="merge/17")
    proof = proof_at(
        supplied, number=17, inputs=FrozenList(), mode=ProofMode.PUBLISH
    )
    assert proof is not None
    assert not exact_sources(proof, shell=supplied)
    for index, ref in enumerate((MAIN, PR)):
        _ = repo.references.create(
            f"refs/worktree/librarian/outcomes/merge/17/source/{index}",
            origin.lookup_reference(ref).target,
        )
    same = repo.create_commit(
        RUNS_REF,
        SIGNER,
        SIGNER,
        "Merge notes",
        repo.head.peel(pygit2.Commit).tree_id,
        [head],
    )
    assert exact_sources(proof, shell=supplied)
    _ = repo.references.create(
        RUNS_REF, repo.revparse_single("HEAD^").id, force=True
    )
    assert same != repo.lookup_reference(RUNS_REF).target
    assert not exact_sources(proof, shell=supplied)
