from typing import Final
lazy from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import reported_findings
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

from tests.crates import MANIFEST

VISIBILITIES: Final = FrozenOrderedDict.of({
    "Cargo.toml": MANIFEST + "\n[workspace]\n",
    "src/lib.rs": """\
pub(in crate) fn crate_named() {}
pub(crate) fn crate_canonical() {}
#[path = "shared.rs"]
mod shallow;
#[path = "owner.rs"]
mod owner;
pub mod inline {
    pub(super) struct Port(
        pub(super) u8,
    );
    impl Port {
        pub(super) fn new(value: u8) -> Self { Self(value) }
    }
    pub(in super) use std::num::NonZeroU8;
    pub mod child {
        pub(super) fn inline_parent() {}
        pub(in crate::inline) fn inline_ancestor() {}
        pub(in super::super) fn to_root() {}
    }
}
mod é { mod owner { pub(super) fn narrow() {} pub(in crate) fn wide() {} } }
""",
    "src/owner.rs": """\
#[path = "shared.rs"]
mod deep;
#[path = "restricted.rs"]
mod restricted;
""",
    "src/shared.rs": "pub(super) fn differently_loaded() {}\n",
    "src/restricted.rs": """\
pub(super) struct State(
    pub(super) u8,
);
impl State {
    pub(super) fn new(value: u8) -> Self { Self(value) }
}
pub(in crate::owner) fn narrow() {}
pub(in crate) fn explicit_root() {}
#[cfg(any())]
pub(super) fn unavailable() {}
#[cfg(test)] pub(super) fn tested() {}
pub(super) use std::num::NonZeroU16;
#[cfg(test)] pub(in crate) fn wide() {}
""",
})


def test_visibility_uses_resolved_reach_for_each_written_modifier(
    tmp_path: Path,
) -> None:
    retained = reported_findings(
        "rust",
        root=tmp_path / "project",
        files=VISIBILITIES,
        rules=FrozenOrderedSet(("vis-crate",)),
        tools=SUBPROCESSES,
    )
    assert FrozenList(sorted(retained)) == FrozenList((
        "src/lib.rs:12: vis-crate",
        "src/lib.rs:14: vis-crate",
        "src/lib.rs:18: vis-crate",
        "src/lib.rs:1: vis-crate",
        "src/lib.rs:21: vis-crate",
        "src/lib.rs:8: vis-crate",
        "src/lib.rs:9: vis-crate",
        "src/restricted.rs:13: vis-crate",
        "src/restricted.rs:8: vis-crate",
        "src/shared.rs:1: vis-crate",
    ))


def test_visibility_keeps_syntax_candidates_without_a_manifest(
    tmp_path: Path,
) -> None:
    retained = reported_findings(
        "rust",
        root=tmp_path / "project",
        files=FrozenOrderedDict.of({
            "src/lib.rs": "mod owner { mod child { pub(super) fn narrow() {} pub(in crate) fn wide() {} } }",
        }),
        rules=FrozenOrderedSet(("vis-crate",)),
        tools=SUBPROCESSES,
    )
    assert FrozenList(retained) == FrozenList(("src/lib.rs:1: vis-crate",))
