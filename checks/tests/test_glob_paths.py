from pathlib import Path, PurePosixPath

from standards_testkit.helpers import NO_REPOSITORY, ok
from standards_testkit.worktrees import repository, tracked, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
)

from checks.base.git_index import listed, project_ignored
from checks.runtime.git import worktree


def test_the_glob_filter_lists_project_paths_as_a_case_pattern_does(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "part/.github/workflows/ci.yml": "",
            "part/.github/workflows/deep/release.yaml": "",
            "part/.github/workflows/notes.md": "",
            "part/.github/dependabot.yml": "",
            ".github/workflows/outside.yml": "",
        }),
    )
    taken = worktree(root / "part")
    globs = (".github/workflows/*.yml", ".github/workflows/*.yaml")
    assert listed(taken, globs=globs) == (
        PurePosixPath(".github/workflows/ci.yml"),
        PurePosixPath(".github/workflows/deep/release.yaml"),
    )
    assert listed(taken, globs=()) == ()
    assert listed(NO_REPOSITORY, globs=globs) == ()


def test_the_ignored_files_of_a_project_are_named_from_its_folder(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path)
    write(
        root,
        files=FrozenOrderedDict.of({
            "part/kept.log": "",
            "other/kept.log": "",
            "top.log": "",
        }),
    )
    tracked(root)
    write(root, files=FrozenOrderedDict.of({".gitignore": "*.log\n"}))
    whole = ok(worktree(root))
    part = ok(worktree(root / "part"))
    assert FrozenList.of(project_ignored(whole)) == (
        "other/kept.log",
        "part/kept.log",
        "top.log",
    )
    assert FrozenList.of(project_ignored(part)) == ("kept.log",)
