from pathlib import Path
from typing import Final

import pygit2
import pytest
from standards_testkit.helpers import GIT, ok
from standards_testkit.shells import shell
from standards_testkit.worktrees import repository, tracked, write
from std.codec import json
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

from checks.cli import commanded
from checks.runtime.git import git

DECLARED: Final = """\
[[baseline]]
path = "game_boundary.toml"
select = ["*", "decisions"]
direction = "decrease"
"""
BOUNDARY: Final = "game_boundary.toml"
PASSAGE: Final = '["production/passage.rs"]\ndecisions = {}\n'


def commit(folder: Path, *, files: OrderedMapping[str, str]) -> str:
    write(folder, files=files)
    tracked(folder)
    repo = pygit2.Repository(folder)
    signer = pygit2.Signature("fixture", "fixture@localhost")
    return str(
        repo.create_commit(
            "HEAD",
            signer,
            signer,
            "fixture",
            repo.index.write_tree(),
            [] if repo.head_is_unborn else [repo.head.target],
        )
    )


def test_verify_rejects_a_relaxed_declared_baseline(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(37)}))
    assert commanded(shell(root), given=("verify",)) == 1
    message = capsys.readouterr().err
    assert "game_boundary.toml" in message
    assert "production/passage.rs" in message
    assert "decisions" in message
    assert "36 to 37" in message


def test_verify_allows_a_baseline_to_tighten(tmp_path: Path) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(42),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(41)}))
    assert commanded(shell(root), given=("verify",)) == 0


REPLAY: Final = """\
[[baseline]]
path = "replay.toml"
select = ["case", "*", "counts", "null_cuts"]
identity = "id"
direction = "decrease"

[[baseline]]
path = "replay.toml"
select = ["case", "*", "counts", "null_fields"]
identity = "id"
direction = "decrease"
"""
SHOT: Final = """\
[[case]]
id = "shaft-actor-picture"
[case.counts]
null_cuts = {}
null_fields = {}
"""
WITNESS: Final = """\
[[case]]
id = "another-witness"
[case.counts]
null_cuts = 99
null_fields = 9000
"""


def test_verify_matches_reordered_rows_and_reports_both_relaxations(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": REPLAY,
            "replay.toml": SHOT.format(36, 7261) + WITNESS,
        }),
    )
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "replay.toml": WITNESS + SHOT.format(37, 7291),
        }),
    )
    assert commanded(shell(root), given=("verify",)) == 1
    message = capsys.readouterr().err
    assert (
        "shaft-actor-picture / counts / null_cuts` moved from 36 to 37"
        in message
    )
    assert (
        "shaft-actor-picture / counts / null_fields` moved from 7261 to 7291"
        in message
    )
    assert "another-witness" not in message


def test_verify_rejects_duplicate_array_row_identities(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": REPLAY,
            "replay.toml": SHOT.format(36, 7261),
        }),
    )
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "replay.toml": SHOT.format(36, 7261) + SHOT.format(37, 7261),
        }),
    )
    assert commanded(shell(root), given=("verify",)) == 1
    assert "rows with unique declared identities" in capsys.readouterr().err


EXCEPTION: Final = """\
[[exception]]
path = "game_boundary.toml"
rule = "baseline"
reason = "Approved under the migration plan"
[exception.allowance]
key = ["production/passage.rs", "decisions"]
before = 36
after = {}
"""
RATIONALE: Final = """\
[exception.allowance.rationale]
document = "LEGACY.md"
row = "migration-plan"
"""


@pytest.mark.parametrize(
    ("after", "rationale_text", "expected"),
    FrozenList((
        (37, None, 0),
        (37, "## Migration plan\n", 0),
        (
            37,
            "| ID | Decision |\n| --- | --- |\n| migration-plan | Approved |\n",
            0,
        ),
        (37, "## Different plan\n", 1),
        (38, "## Migration plan\n", 1),
    )),
)
def test_verify_requires_an_exact_allowance_and_any_cited_rationale(
    tmp_path: Path,
    *,
    after: int,
    rationale_text: str | None,
    expected: int,
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    reference = RATIONALE if rationale_text is not None else ""
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            BOUNDARY: PASSAGE.format(37),
            "exceptions.toml": EXCEPTION.format(after) + reference,
            "LEGACY.md": rationale_text or "",
        }),
    )
    assert commanded(shell(root), given=("verify",)) == expected


@pytest.mark.parametrize(
    ("path_text", "text", "message"),
    FrozenList((
        ("checks.toml", "", "removed or changed the baseline declaration"),
        (
            "checks.toml",
            DECLARED.replace("decrease", "increase"),
            "removed or changed the baseline declaration",
        ),
        (BOUNDARY, "", "selects no baseline values"),
        (BOUNDARY, PASSAGE.format("true"), "must hold an integer"),
        (
            BOUNDARY,
            PASSAGE.format(36).replace("decisions", "obsolete"),
            "selects no baseline values",
        ),
        (
            BOUNDARY,
            '["production/another.rs"]\ndecisions = 10\n',
            "removed baseline key",
        ),
    )),
)
def test_verify_prevents_hiding_values_or_reversing_the_direction(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    path_text: str,
    text: str,
    message: str,
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({path_text: text}))
    assert commanded(shell(root), given=("verify",)) == 1
    assert message in capsys.readouterr().err


def github_event(
    path: Path,
    *,
    name: str,
    head: str,
    payload: json.Value,
) -> FrozenOrderedDict[str, str]:
    _ = path.write_text(ok(json.encode(payload)), encoding="utf-8")
    return FrozenOrderedDict.of({
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": name,
        "GITHUB_EVENT_PATH": path.as_posix(),
        "GITHUB_SHA": head,
    })


def test_verify_uses_the_merge_group_base_instead_of_the_first_parent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    base = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(42)}))
    head = commit(
        root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(37)})
    )
    environment = github_event(
        tmp_path / "event.json",
        name="merge_group",
        head=head,
        payload=FrozenOrderedDict.of({
            "merge_group": FrozenOrderedDict.of({
                "base_sha": base,
                "head_sha": head,
            }),
        }),
    )
    assert (
        commanded(shell(root, environment=environment), given=("verify",)) == 1
    )
    assert "36 to 37" in capsys.readouterr().err


def test_verify_fails_when_the_push_base_is_unavailable(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    head = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    base = "1" * 40
    environment = github_event(
        tmp_path / "event.json",
        name="push",
        head=head,
        payload=FrozenOrderedDict.of({"before": base, "after": head}),
    )
    assert (
        commanded(shell(root, environment=environment), given=("verify",)) == 1
    )
    assert f"accepted base {base} is unavailable" in capsys.readouterr().err


def test_verify_allows_a_new_baseline_file_and_declaration(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    _ = commit(root, files=FrozenOrderedDict.of({"checks.toml": ""}))
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    assert commanded(shell(root), given=("verify",)) == 0


def test_verify_does_not_treat_a_shallow_candidate_as_a_root_commit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(37)}))
    shallow = tmp_path / "shallow"
    cloned = git(
        GIT,
        "clone",
        "--depth=1",
        root.as_uri(),
        shallow.as_posix(),
        directory=tmp_path.as_posix(),
    )
    assert cloned.returncode == 0, cloned.stderr
    assert commanded(shell(shallow), given=("verify",)) == 1
    assert (
        "parent is unavailable in the shallow checkout"
        in capsys.readouterr().err
    )


def test_verify_does_not_read_the_worktree_as_the_candidate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(37)}))
    write(
        root,
        files=FrozenOrderedDict.of({
            BOUNDARY: PASSAGE.format(34),
            "exceptions.toml": EXCEPTION.format(37),
        }),
    )
    assert commanded(shell(root), given=("verify",)) == 1
    result = capsys.readouterr().err
    assert "worktree differs from the Git candidate" in result
    assert "36 to 37" in result


def test_verify_enforces_an_increasing_baseline(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED.replace("decrease", "increase"),
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(37)}))
    assert commanded(shell(root), given=("verify",)) == 0
    _ = commit(root, files=FrozenOrderedDict.of({BOUNDARY: PASSAGE.format(36)}))
    assert commanded(shell(root), given=("verify",)) == 1
    assert "moved from 37 to 36" in capsys.readouterr().err


def test_verify_rejects_a_malformed_event(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    head = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: PASSAGE.format(36),
        }),
    )
    environment = github_event(
        tmp_path / "event.json", name="push", head=head, payload="invalid"
    )
    assert (
        commanded(shell(root, environment=environment), given=("verify",)) == 1
    )
    assert "GitHub event:" in capsys.readouterr().err


def test_verify_rejects_a_worktree_symlink_with_matching_contents(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repository(tmp_path)
    contents = PASSAGE.format(36)
    _ = commit(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": DECLARED,
            BOUNDARY: contents,
        }),
    )
    copy = tmp_path / "same-contents.toml"
    _ = copy.write_text(contents)
    path = root / BOUNDARY
    path.unlink()
    path.symlink_to(copy)
    assert commanded(shell(root), given=("verify",)) == 1
    assert f"{BOUNDARY}: worktree differs from the Git candidate" in (
        capsys.readouterr().err
    )
