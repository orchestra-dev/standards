from typing import Final
lazy from pathlib import Path

from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import entry
from standards_testkit.shells import reported_findings
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet

LIBRARY: Final = """\
#[derive(Debug, Display)]
pub struct Config;

pub struct Listener;

impl Listener {
    #[cfg(feature = "tls")]
    pub fn socket(&self) {}
}
"""
NAMED: Final = (
    entry("src/lib.rs", rule="construct-derive")
    + 'names = ["Config"]\n'
    + entry("src/lib.rs", rule="cfg-predicate")
    + 'names = ["Listener.socket"]\n'
)


def test_an_attribute_s_finding_is_named_by_the_item_it_precedes(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({
        "src/lib.rs": LIBRARY,
        "exceptions.toml": NAMED,
    })
    rules = FrozenOrderedSet[str]("construct-derive", "cfg-predicate")
    assert (
        FrozenList.of(
            reported_findings(
                "rust",
                root=tmp_path / "project",
                files=files,
                rules=rules,
                tools=SUBPROCESSES,
            )
        )
        == ()
    )
