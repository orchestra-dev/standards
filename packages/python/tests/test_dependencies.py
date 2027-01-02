from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from checks.base.git_index import Entry, Snapshot
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from standards_python.rules.dependencies import (
    called_side,
    dependent_use,
    distribution,
    folder_of,
    git_manifest,
    inside,
    manifest_folders,
    own_callers,
    pinned,
    python_entries,
    requirement,
)
from standards_python.rules.pyproject import UvOrigin, UvSource
from tests.texts import (
    dependency_roots,
    entry_points,
    inherited_sources,
    path_sources,
    pyproject,
    use_of,
    workspace_names,
    workspace_sourced,
)

SOURCED: Final = """
[tool.uv.sources]
near = { path = "../near" }
Member_One = { workspace = true }
absent = { workspace = true }
split = [{ path = "../split-a" }, { path = "../split-b" }]
remote = { git = "https://example.com/remote" }
"""


def test_dependency_roots_follow_path_and_workspace_sources() -> None:
    members = FrozenOrderedDict.of({
        "member-one": PurePosixPath("/ws/one"),
        "other": PurePosixPath("/ws/x"),
    })
    assert dependency_roots(SOURCED, members) == (
        PurePosixPath("../near"),
        PurePosixPath("/ws/one"),
        PurePosixPath("../split-a"),
        PurePosixPath("../split-b"),
    )
    assert dependency_roots(None, members) == ()


def test_a_member_inherits_the_root_sources_it_does_not_name() -> None:
    root = """
[tool.uv.sources]
Shared_Lib = { git = "https://example.com/shared" }
near = { path = "libs/near" }
own = { workspace = true }
"""
    member = '[tool.uv.sources]\nOwn = { path = "../own" }\n'
    assert inherited_sources(member, root, PurePosixPath("../..")) == (
        UvSource(name="own", path=PurePosixPath("../own")),
        UvSource(name="shared-lib", origins=FrozenOrderedSet(UvOrigin.GIT)),
        UvSource(name="near", path=PurePosixPath("../../libs/near")),
    )


def test_workspace_sourced() -> None:
    assert workspace_sourced(SOURCED)
    assert not workspace_sourced('[tool.uv.sources]\nx = { path = "x" }\n')
    assert not workspace_sourced(None)
    assert workspace_sourced(
        '[tool.uv.sources]\nx = [{ path = "x" }, { workspace = true }]\n',
    )


def test_path_and_workspace_sources_are_listed_by_distribution() -> None:
    assert path_sources(SOURCED) == (
        ("near", PurePosixPath("../near")),
        ("split", PurePosixPath("../split-a")),
        ("split", PurePosixPath("../split-b")),
    )
    assert workspace_names(SOURCED) == ("member-one", "absent")


def test_distribution_names_are_normalized() -> None:
    assert distribution("Member_One.two--Three") == "member-one-two-three"


def test_a_requirement_names_its_distribution() -> None:
    assert requirement("Some_Lib[extra]>=1; python_version > '3'") == "some-lib"
    assert not requirement(">=1")


REQUIRING: Final = """
[project]
dependencies = ["Run_Time>=1"]
[dependency-groups]
dev = ["dev-only", {include-group = "docs"}]
"""


def test_use_of_tells_a_runtime_from_a_dev_dependency() -> None:
    assert use_of(REQUIRING, "run-time") == "runtime"
    assert use_of(REQUIRING, "dev_only") == "dev"
    assert use_of(REQUIRING, "docs") is None
    assert use_of(None, "run-time") is None


def test_entry_points_name_the_object_each_loads() -> None:
    text = """
[project.entry-points.one]
a = "pkg.mod:OBJECT"
b = "pkg.other:Class.method"
[project.entry-points.two]
c = "pkg.module_only"
"""
    assert entry_points(text) == (("pkg.mod", "OBJECT"), ("pkg.other", "Class"))


def snapshot(prefix: str) -> Snapshot:
    listed = (
        "app/main.py",
        "app/tests/test_main.py",
        "app/pyproject.toml",
        "lib/core.py",
        "lib/tests/test_core.py",
        "lib/README.md",
        "lib/pyproject.toml",
        "pyproject.toml",
    )
    return Snapshot(
        root=Path("/repo"),
        prefix=prefix,
        tree="tree",
        index=FrozenList(),
        worktree=FrozenList.of(
            Entry(path=PurePosixPath(path), mode="100644", blob="blob")
            for path in listed
        ),
        ignored=FrozenList(),
    )


def paths(entries: Iterable[Entry]) -> OrderedSequence[str]:
    return FrozenList.of(entry.path.as_posix() for entry in entries)


def test_a_snapshot_names_the_folder_of_its_project() -> None:
    assert folder_of(snapshot("")) == PurePosixPath()
    assert folder_of(snapshot("app/")) == PurePosixPath("app")
    assert folder_of(snapshot("appX/")) == PurePosixPath("appX")


def test_inside_gives_the_path_below_a_folder() -> None:
    assert inside(
        PurePosixPath(), path=PurePosixPath("app/main.py")
    ) == PurePosixPath("app/main.py")
    assert inside(
        PurePosixPath("app"), path=PurePosixPath("app/main.py")
    ) == PurePosixPath("main.py")
    assert (
        inside(PurePosixPath("app"), path=PurePosixPath("apps/main.py")) is None
    )
    assert (
        inside(PurePosixPath("app"), path=PurePosixPath("lib/app/main.py"))
        is None
    )


def test_python_entries_take_one_side_of_a_folder() -> None:
    taken = snapshot("")
    library = PurePosixPath("lib")
    assert paths(python_entries(taken, folder=library, side="sources")) == (
        "lib/core.py",
    )
    assert paths(python_entries(taken, folder=library, side="tests")) == (
        "lib/tests/test_core.py",
    )
    root = PurePosixPath()
    assert paths(python_entries(taken, folder=root, side="sources")) == (
        "app/main.py",
        "lib/core.py",
    )


def test_manifest_folders_leave_out_the_project_itself() -> None:
    taken = snapshot("")
    app = PurePosixPath("app")
    assert FrozenList.of(manifest_folders(taken, folder=app)) == (
        PurePosixPath("lib"),
        PurePosixPath(),
    )
    root = PurePosixPath()
    assert FrozenList.of(manifest_folders(taken, folder=root)) == (
        PurePosixPath("app"),
        PurePosixPath("lib"),
    )


DEPENDENT: Final = """
[project]
name = "app"
dependencies = ["lib", "unsourced"]
[dependency-groups]
dev = ["member"]
[tool.uv.sources]
lib = { path = "../lib" }
member = { workspace = true }
"""


def test_a_dependent_uses_a_folder_its_sources_reach() -> None:
    declared = pyproject(DEPENDENT)
    assert (
        dependent_use(
            declared,
            dependent=PurePosixPath("app"),
            folder=PurePosixPath("lib"),
            name="Lib",
        )
        == "runtime"
    )
    assert (
        dependent_use(
            declared,
            dependent=PurePosixPath("app"),
            folder=PurePosixPath("anywhere"),
            name="member",
        )
        == "dev"
    )
    assert (
        dependent_use(
            declared,
            dependent=PurePosixPath("app"),
            folder=PurePosixPath("lib"),
            name="unsourced",
        )
        is None
    )
    assert (
        dependent_use(
            declared,
            dependent=PurePosixPath("app"),
            folder=PurePosixPath("other"),
            name="lib",
        )
        is None
    )
    assert (
        dependent_use(
            declared,
            dependent=PurePosixPath("app/deep"),
            folder=PurePosixPath("lib"),
            name="lib",
        )
        is None
    )
    assert (
        dependent_use(
            pyproject("[project\n"),
            dependent=PurePosixPath("app"),
            folder=PurePosixPath("lib"),
            name="lib",
        )
        is None
    )


def test_a_dev_use_is_called_from_the_tests() -> None:
    assert called_side("runtime") == "sources"
    assert called_side("dev") == "tests"


def test_the_project_calls_its_tests_from_its_sources() -> None:
    taken = snapshot("app/")
    assert FrozenList.of(own_callers(taken, side="sources")) == ()
    assert paths(own_callers(taken, side="tests")) == ("app/main.py",)


def test_a_locked_git_source_pins_its_commit_and_subdirectory() -> None:
    found = pinned("My_Lib", source="https://x.invalid?subdirectory=py#abc")
    assert found is not None
    assert (found.name, found.commit) == ("my-lib", "abc")
    assert git_manifest(found) == PurePosixPath("py/pyproject.toml")
    assert pinned("lib", source="") is None
