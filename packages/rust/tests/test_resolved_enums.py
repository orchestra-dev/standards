from pathlib import Path
lazy from collections.abc import Iterator

import pytest
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import ok
from standards_testkit.shells import real
from std import runtime
from std.collections import FrozenList, FrozenOrderedSet

from standards_rust.languages.resolved import AnalysisMode, analysed
from tests.compiler import fixture_driver
from tests.crates import MANIFEST, crate


def test_enum_inventory_reports_resolved_macro_and_from_conversions(
    tmp_path: Path,
) -> None:
    crate(
        tmp_path,
        source="""\
pub mod input {
    #[repr(u8)]
    pub enum Heading { North, East, South }
}
pub mod output {
    pub enum Heading { South, East, North }
}
use input::Heading as Original;
type Destination = output::Heading;
use output::Heading::North as Up;
impl From<Original> for Destination {
    fn from(value: Original) -> Self {
        match value {
            Original::North => Up,
            Original::East => { Self::East },
            Original::South => Self::South,
        }
    }
}

macro_rules! reverse {
    ($($name:ident),+) => {
        pub fn reverse(value: Destination) -> Original {
            match value { $(Destination::$name => Original::$name),+ }
        }
    };
}
reverse!(North, East, South);
""",
    )
    pairs = FrozenOrderedSet.of(pair_messages(tmp_path))
    [message] = pairs
    assert "input::Heading" in message
    assert "output::Heading" in message
    assert "[North, East, South]" in message
    assert "[South, East, North]" in message
    assert "repr(u8)" in message
    assert "Declaration order differs." in message
    assert "lib.rs:3" in message
    assert "lib.rs:6" in message
    assert "lib.rs:13" in message
    assert "lib.rs:28" in message

    given = real(tmp_path, tools=SUBPROCESSES)
    inspection = analysed(given, prebuilt=fixture_driver())
    result = ok(inspection > runtime.run(core_limit=1))
    assert isinstance(result, FrozenList)
    assert all(
        finding.rule != "enum-pair"
        for report in result
        for finding in report.findings
    )


def pair_messages(project: Path) -> Iterator[str]:
    given = real(project, tools=SUBPROCESSES)
    inventory = analysed(
        given, mode=AnalysisMode.INVENTORY, prebuilt=fixture_driver()
    )
    reports = ok(inventory > runtime.run(core_limit=1))
    assert isinstance(reports, FrozenList)
    assert (given.logs / "inventory.json").is_file()
    return (
        finding.message
        for report in reports
        for finding in report.findings
        if finding.rule == "enum-pair"
    )


@pytest.mark.parametrize(
    ("discriminant", "reverse"),
    FrozenList(
        ("", ""),
        ("", "match value { Other::A => Original::A, _ => Original::B }"),
        ("", "match value { Other::A | Other::B => Original::A }"),
        (
            "",
            "match value { Other::A => Original::B, Other::B => Original::A }",
        ),
        (
            "",
            "match value { Other::A => { observe(); Original::A }, Other::B => Original::B }",
        ),
        (
            "",
            "match value { Other::A if ready() => Original::A, Other::B => Original::B, _ => Original::A }",
        ),
        (
            " = 3",
            "match value { Other::A => Original::A, Other::B => Original::B }",
        ),
    ),
    ids=FrozenList(
        "one-way",
        "wildcard",
        "lossy",
        "swapped",
        "effect",
        "guard",
        "explicit-discriminant",
    ),
)
def test_enum_inventory_ignores_translations_without_an_exact_reverse(
    tmp_path: Path,
    discriminant: str,
    *,
    reverse: str,
) -> None:
    backward = (
        f"pub fn backward(value: Other) -> Original {{ {reverse} }}"
        if reverse
        else ""
    )
    crate(
        tmp_path,
        source=f"""\
pub enum Original {{ A{discriminant}, B }}
pub enum Other {{ A, B }}
pub enum Unrelated {{ A, B }}
pub fn observe() {{}}
pub fn ready() -> bool {{ true }}
pub fn forward(value: Original) -> Other {{
    match value {{ Original::A => Other::A, Original::B => Other::B }}
}}
pub fn from_unrelated(value: Unrelated) -> Original {{
    match value {{ Unrelated::A => Original::A, Unrelated::B => Original::B }}
}}
{backward}
""",
    )
    assert not FrozenOrderedSet.of(pair_messages(tmp_path))


def test_enum_inventory_resolves_definitions_in_dependencies(
    tmp_path: Path,
) -> None:
    provider = tmp_path / "provider"
    crate(
        provider,
        source="""\
#[derive(serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
#[repr(u16)]
pub enum Heading { Published, #[serde(rename = "draft")] Draft }
""",
    )
    _ = (provider / "Cargo.toml").write_text(
        MANIFEST.replace("example", "provider")
        + '\n[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    )
    crate(
        tmp_path,
        source="""\
use ::provider::Heading as External;
pub enum Heading { Draft, Published }

macro_rules! convert {
    ($($name:ident),+) => {
        pub fn from_external(value: External) -> Heading {
            match value { $(External::$name => Heading::$name),+ }
        }
        pub fn to_external(value: Heading) -> External {
            match value { $(Heading::$name => External::$name),+ }
        }
    };
}
convert!(Draft, Published);
""",
    )
    _ = (tmp_path / "Cargo.toml").write_text(
        MANIFEST + '\n[dependencies]\nprovider = { path = "provider" }\n'
    )
    [message] = FrozenOrderedSet.of(pair_messages(tmp_path))
    assert "provider::Heading" in message
    assert "repr(u16)" in message
    assert "derive(serde::Serialize)" in message
    assert "derive(serde::Deserialize)" in message
    assert 'serde(rename_all = "snake_case")' in message
    assert 'Draft #[serde(rename = "draft")]' in message
    assert "from_external" in message
    assert "to_external" in message
