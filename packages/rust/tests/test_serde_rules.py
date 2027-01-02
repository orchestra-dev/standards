from typing import Final
lazy from pathlib import Path

from checks.rules.repository.policy import Policy
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import posix_paths
from standards_testkit.shells import reported_findings
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from standards_rust.rules.drift import RUST
from tests.policies import policy_run
from tests.serde_samples import CODEC, FIXTURE, OTHER

DECLARATIONS: Final = """\
type Pair = ((Cell, Cursor), (Note,));
type Grouped = ((Cell, Cursor));
const SHOWN: bool = true;
type Stored = Option<bool>;
type Predicate = fn(&Cell) -> bool;
#[derive(serde::Serialize, serde::Deserialize)]
#[serde(into = r#"bool"#, from = "bool")]
enum RoomMarkFlag { Clear, Set }
"""
SURROGATES: Final = """\
use serde::{Deserialize, Deserializer, Serialize, Serializer};

#[derive(Deserialize, Serialize)]
#[serde(transparent)]
struct RawPower(bool);
type RawMenu = Option<bool>;

fn read<D: Deserializer<'static>>(input: D) { RawPower::deserialize(input); }
fn menu<D: Deserializer<'static>>(input: D) { RawMenu::deserialize(input); }
fn write<S: Serializer>(choice: Power, output: S) { RawPower(choice.is_off()).serialize(output); }

mod unrelated {
    use serde::{Deserializer, Deserialize};
    struct RawPower;
    fn read<D: Deserializer<'static>>(input: D) { RawPower::deserialize(input); }
}
"""
FOCUSED_RULES: Final = FrozenOrderedSet[str](
    "tuple-ours",
    "bool-position",
    "bool-literal",
    "serde-bool-wire",
    "serde-keys",
)


def diagnosed(source: str) -> OrderedSequence[tuple[str, int]]:
    found = policy_run(
        Policy(
            configuration=RUST,
            standards="/std",
            files=posix_paths((FIXTURE,)),
        ),
        FrozenOrderedDict.of({
            FIXTURE: source,
            "/std/packages/rust/config/clippy.toml": "",
        }),
    )
    return FrozenList.of(
        (str(finding.rule), finding.line)
        for finding in found.findings
        if str(finding.rule).startswith("serde-") and finding.line is not None
    )


def test_bool_wire_reports_operations_on_the_serde_parameter() -> None:
    assert diagnosed(CODEC) == (
        ("serde-bool-codec", 4),
        ("serde-bool-codec", 8),
        ("serde-bool-codec", 12),
        ("serde-bool-codec", 16),
        ("serde-bool-codec", 20),
        ("serde-bool-codec", 24),
    )


def test_native_bits_and_generic_codec_methods_stay_available() -> None:
    assert not diagnosed(OTHER)


def test_the_codec_follows_local_boolean_surrogates() -> None:
    assert diagnosed(SURROGATES) == (
        ("serde-bool-codec", 8),
        ("serde-bool-codec", 9),
        ("serde-bool-codec", 10),
    )


def test_each_product_and_boolean_wire_conversion_has_one_finding(
    tmp_path: Path,
) -> None:
    files = FrozenOrderedDict.of({FIXTURE: DECLARATIONS})
    assert FrozenList.of(
        reported_findings(
            "rust",
            root=tmp_path / "project",
            files=files,
            rules=FOCUSED_RULES,
            tools=SUBPROCESSES,
        )
    ) == (
        "tests/fixture.rs:1: tuple-ours",
        "tests/fixture.rs:1: tuple-ours",
        "tests/fixture.rs:1: tuple-ours",
        "tests/fixture.rs:2: tuple-ours",
        "tests/fixture.rs:3: bool-position",
        "tests/fixture.rs:4: bool-position",
        "tests/fixture.rs:7: serde-bool-wire",
    )
