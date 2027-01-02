from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.values import reason_of
from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)

from tests.crates import MANIFEST

SHADOW: Final = """\
macro_rules! assert_eq {
    ($left:expr, $right:expr) => { let _ = ($left, $right); };
}
"""


def comparisons(
    root: Path,
    files: OrderedMapping[str, str],
) -> OrderedSequence[str]:
    project = tracked_project(
        root / "project",
        files=FrozenOrderedDict.of({"Cargo.toml": MANIFEST}) | files,
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert reason_of(result.status) is None
    return FrozenList.of(
        f"{row.path}:{row.line}"
        for row in result.findings
        if row.rule == "construct-macro"
    )


def test_only_the_standard_comparisons_get_the_test_allowance(
    tmp_path: Path,
) -> None:
    source = """\
pub fn production() {
    assert_eq!(1, 1);
    assert_ne!(1, 2);
}
#[cfg(test)]
mod tests {
    macro_rules! assert_eq {
        ($left:expr, $right:expr) => { let _ = ($left, $right); };
    }
    macro_rules! assert_ne {
        ($left:expr, $right:expr) => {};
    }
    #[test]
    fn values() {
        assert_eq!(1, 2);
        assert_ne!(1, 1);
        std::assert_eq!(1, 1);
        core::assert_ne!(1, 2);
        assert!(true);
    }
}
#[test]
fn direct() {
    assert_eq!(1, 1);
    assert_ne!(1, 2);
}
"""
    assert comparisons(
        tmp_path, FrozenOrderedDict.of({"src/lib.rs": source})
    ) == (
        "src/lib.rs:2",
        "src/lib.rs:3",
        "src/lib.rs:19",
        "src/lib.rs:15",
        "src/lib.rs:16",
    )


def test_a_renamed_macro_must_still_do_the_written_comparison(
    tmp_path: Path,
) -> None:
    source = """\
#[cfg(test)]
mod tests {
    macro_rules! skip { ($a:expr, $b:expr) => {}; }
    use skip as assert_ne;
    use core::assert_ne as assert_eq;
    #[test]
    fn renamed() {
        assert_eq!(1, 2);
        assert_ne /* compare */ !(1, 1);
    }
}
#[test]
fn ordinary_macro() {
    use core::matches as assert_eq;
    assert_eq!(1, 1);
}
"""
    assert comparisons(
        tmp_path, FrozenOrderedDict.of({"src/lib.rs": source})
    ) == (
        "src/lib.rs:8",
        "src/lib.rs:9",
        "src/lib.rs:15",
    )


def test_a_qualified_comparison_checks_the_definition(tmp_path: Path) -> None:
    source = """\
#[cfg(test)]
mod tests {
    mod core {
        macro_rules! skip { ($a:expr, $b:expr) => {}; }
        pub(super) use skip as assert_eq;
    }
    #[test]
    fn values() {
        core::assert_eq!(1, 2);
        std::assert_ne!(1, 2);
    }
}
"""
    assert comparisons(
        tmp_path, FrozenOrderedDict.of({"src/lib.rs": source})
    ) == ("src/lib.rs:9",)


@pytest.mark.parametrize(
    "source",
    FrozenList("mod custom; mod standard;", "mod standard; mod custom;"),
)
def test_a_real_comparison_cannot_hide_another_inclusion(
    tmp_path: Path,
    source: str,
) -> None:
    assert comparisons(
        tmp_path,
        FrozenOrderedDict.of({
            "src/lib.rs": "#![cfg(test)]\n" + source,
            "src/custom.rs": SHADOW + '#[path = "checks.rs"] mod checks;\n',
            "src/standard.rs": '#[path = "checks.rs"] mod checks;\n',
            "src/checks.rs": """\
#![cfg(test)]
#[test]
fn values() {
    assert_eq!(1, 2);
    assert_ne!(1, 2);
}
""",
        }),
    ) == ("src/checks.rs:4",)


def test_only_trait_doubles_can_panic_in_a_test_file(tmp_path: Path) -> None:
    source = """\
trait Run { fn turn(&self); }
struct Never;
impl Run for Never { fn turn(&self) { panic!("unexpected"); } }
impl Never { fn call(&self) { panic!("unexpected"); } }
"""
    assert comparisons(
        tmp_path,
        FrozenOrderedDict.of({
            "src/lib.rs": source,
            "tests/double.rs": source,
        }),
    ) == ("src/lib.rs:3", "src/lib.rs:4", "tests/double.rs:4")
