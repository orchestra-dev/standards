from functools import partial
from pathlib import Path
from typing import Final

from checks.plan.reads import named
from checks.runtime.holds import Claiming, Opened, claims_of, files_in, keyed
from librarian.core.keys import Part
from librarian.core.tree import RepoPath, Segment
from librarian.shell.interfaces.library import Keys
from standards_testkit.worktrees import track, tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.plan.reads import Keying

from standards_rust.languages.keyings import API, CORE, CRATES, FORMAT, LINT

WORKSPACE: Final = """\
[workspace]
members = ["a", "b", "c"]

[workspace.lints.rust]
unsafe_code = "forbid"
"""
A_MANIFEST: Final = """\
[package]
name = "a"
version = "0.1.0"

[dependencies]
b = { path = "../b" }

[lints]
workspace = true
"""
A_SOURCE: Final = """\
use std::fmt;

pub fn f() -> u8 {
    1
}

pub fn g() -> u8 {
    2
}
"""
EXCEPTIONS: Final = """\
[[exception]]
path = "a/src/lib.rs"
rule = "core"
reason = "a reason"

[[exception]]
path = "b/src/lib.rs"
rule = "core"
reason = "b reason"
"""
C_MANIFEST: Final = '[package]\nname = "c"\nversion = "0.1.0"\n'
H_EDITED: Final = "pub fn h() -> u8 {\n    30\n}\n"
EXCEPTED: Final = "exceptions.toml"
SOURCES: Final = FrozenOrderedDict({
    "Cargo.toml": WORKSPACE,
    EXCEPTED: EXCEPTIONS,
    "a/Cargo.toml": A_MANIFEST,
    "a/src/lib.rs": A_SOURCE,
    "b/Cargo.toml": '[package]\nname = "b"\nversion = "0.1.0"\n',
    "b/src/lib.rs": "pub fn h() -> u8 {\n    3\n}\n",
    "c/Cargo.toml": C_MANIFEST,
    "c/src/lib.rs": "pub fn k() -> u8 {\n    4\n}\n",
})
ROOT: Final = Part(path=RepoPath(parts=FrozenList()))
CRATE_A: Final = Part(path=RepoPath(parts=FrozenList((Segment("a"),))))


def rust(path: str) -> bool:
    return path.endswith(".rs")


def keys_of(
    keying: Keying, *, keys: Keys, part: Part = ROOT
) -> FrozenOrderedDict[str, str]:
    found = keyed(
        claims_of(
            Claiming(check="rust check", keying=keying, checkers=FrozenList()),
            library=Opened(keys=keys, part=part),
            files=files_in(keys.tree, part=part, wanted=rust),
            pins=FrozenOrderedDict(),
        ),
        keys=keys,
    )
    return FrozenOrderedDict(
        (named(each.unit.subject), each.key) for each in found.keyed
    )


def refreshed(keys: Keys) -> Keys:
    found = keys.refreshed()
    assert isinstance(found, Keys)
    return found


def changed(
    keying: Keying, *, root: Path, path: str, text: str, part: Part = ROOT
) -> FrozenList[str]:
    keys = Keys.at(root)
    assert isinstance(keys, Keys)
    before = keys_of(keying, keys=keys, part=part)
    write(root, files=FrozenOrderedDict({path: text}))
    track(root / path)
    after = keys_of(keying, keys=refreshed(keys), part=part)
    assert before.keys() == after.keys()
    return FrozenList(
        sorted(name for name, old in before.items() if after.get(name) != old)
    )


def test_a_body_edit_changes_only_the_lint_key_of_its_symbol(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)

    assert changed(
        LINT,
        root=root,
        path="a/src/lib.rs",
        text=A_SOURCE.replace("1\n", "10\n"),
    ) == ("a/src/lib.rs::f",)


def test_workspace_lints_change_every_lint_key_and_a_description_none(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)
    linted = changed(
        LINT,
        root=root,
        path="Cargo.toml",
        text=WORKSPACE.replace("forbid", "deny"),
    )
    described = changed(
        LINT,
        root=root,
        path="c/Cargo.toml",
        text=C_MANIFEST + 'description = "c"\n',
    )

    assert (linted, described) == (
        (
            "a/src/lib.rs::<toplevel>",
            "a/src/lib.rs::f",
            "a/src/lib.rs::g",
            "b/src/lib.rs::<toplevel>",
            "b/src/lib.rs::h",
            "c/src/lib.rs::<toplevel>",
            "c/src/lib.rs::k",
        ),
        (),
    )


def test_a_format_key_reads_its_file_and_the_nearest_rustfmt_config(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)
    body = changed(FORMAT, root=root, path="b/src/lib.rs", text=H_EDITED)
    configured = changed(
        FORMAT, root=root, path="a/rustfmt.toml", text="max_width = 80\n"
    )

    assert (body, configured) == (("b/src/lib.rs",), ("a/src/lib.rs",))


def test_an_exception_rekeys_only_the_symbols_of_the_file_it_names(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)
    edit = partial(EXCEPTIONS.replace, "b reason")

    assert (
        changed(CORE, root=root, path=EXCEPTED, text=edit("b, newly")),
        changed(API, root=root, path=EXCEPTED, text=edit("b, again")),
    ) == (("b/src/lib.rs::<toplevel>", "b/src/lib.rs::h"),) * 2


def test_a_crate_reads_its_dependencies_but_not_its_neighbours(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)
    neighbour = changed(
        CRATES,
        root=root,
        part=CRATE_A,
        path="c/src/lib.rs",
        text="pub fn k() -> u8 {\n    40\n}\n",
    )
    dependency = changed(
        CRATES, root=root, part=CRATE_A, path="b/src/lib.rs", text=H_EDITED
    )

    assert (neighbour, dependency) == ((), ("a",))
