from pathlib import Path
from typing import Final

from checks.runtime.adapters import completed
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import checked
from standards_testkit.shells import real
from std.collections import FrozenList, FrozenOrderedDict

from tests.crates import MANIFEST, crate

ENCODER: Final = """\
pub fn packet<T: serde::Serialize + ?Sized>(input: &T) -> Result<Vec<u8>, serde_json::Error> {
    serde_json::to_vec(input)
}
pub fn unrelated<T: serde::Serialize + ?Sized>(_: &T) -> Result<Vec<u8>, serde_json::Error> {
    Ok(vec![7])
}
"""
RECORD: Final = """\
use serde::Serialize;
use encoder::{packet as pack, unrelated};

pub struct Reading {
    pub field: String,
    pub bytes: Vec<u8>,
}
type Saved<T> = Result<T, serde_json::Error>;

fn content<T: Serialize + ?Sized>(value: &T) -> Saved<Vec<u8>> {
    pack(value).map_err(|why| why)
}

fn prefixed<T: Serialize + ?Sized>(value: &T) -> Saved<Vec<u8>> {
    let bytes = content(value)?;
    let len = bytes.len() as u32;
    Ok([len.to_le_bytes().as_slice(), &bytes].concat())
}

fn streamed<T: Serialize + ?Sized>(value: &T) -> Saved<Vec<u8>> {
    let mut output = Vec::new();
    value.serialize(&mut serde_json::Serializer::new(&mut output))?;
    Ok(output)
}

fn cleared<T: Serialize + ?Sized>(value: &T) -> Saved<Vec<u8>> {
    let mut output = Vec::new();
    value.serialize(&mut serde_json::Serializer::new(&mut output))?;
    output.clear();
    Ok(output)
}

impl Reading {
    pub fn written<T: Serialize + ?Sized>(name: &str, value: &T) -> Saved<Self> {
        Ok(Self { field: name.to_owned(), bytes: streamed(value)? })
    }
    pub fn erased<T: Serialize + ?Sized>(value: &T) -> Saved<Self> {
        Ok(Self { field: "erased".to_owned(), bytes: cleared(value)? })
    }
    pub fn plain<T: Serialize + ?Sized>(name: &str, value: &T) -> Saved<Self> {
        Ok(Self { field: name.to_owned(), bytes: content(value)? })
    }
    pub fn framed<T: Serialize + ?Sized>(name: &str, value: &T) -> Saved<Self> {
        Ok(Self { field: name.to_owned(), bytes: prefixed(value)? })
    }
    pub fn ignored<T: Serialize + ?Sized>(value: &T) -> Saved<Self> {
        Ok(Self { field: "fixed".to_owned(), bytes: unrelated(value)? })
    }
    pub fn discarded<T: Serialize + ?Sized>(value: &T) -> Saved<Self> {
        let _ = content(value)?;
        Ok(Self { field: "fixed".to_owned(), bytes: Vec::new() })
    }
}
"""
CALLS: Final = """\
use records::Reading;
#[derive(serde::Serialize)]
pub enum Phase { Open, Closed }
pub fn saved(flag: bool, items: &[u8], register: u8) {
    let _ = Reading::plain("one", &u8::from(flag));
    let number = flag as u8;
    let borrowed = &number;
    let _ = Reading::framed("two", borrowed);
    let switched = if flag { 0 } else { 1 };
    let _ = Reading::plain("three", &switched);
    let _ = Reading::framed("four", &(flag as u8));
    let _ = Reading::written("five", &number);
    let _ = Reading::erased(&number);
    let _ = Reading::plain("enum", &Phase::Open);
    let _ = Reading::plain("count", &items.len());
    let _ = Reading::plain("packed", &(register | (u8::from(flag) << 4)));
    let _ = Reading::ignored(&u8::from(flag));
    let _ = Reading::discarded(&u8::from(flag));
    if u8::from(flag) == 1 { let _ = items.first(); }
}
"""
DEPENDENCIES: Final = """\
[dependencies]
serde = { version = "1", features = ["derive"] }
serde_json = "1"
"""


def dependency(root: Path, *, name: str, source: str, extra: str = "") -> None:
    folder = root / name
    crate(folder, source=source)
    _ = (folder / "Cargo.toml").write_text(
        MANIFEST.replace("example", name) + DEPENDENCIES + extra
    )


def test_fallible_encoders_carry_borrowed_numeric_choices_to_a_field(
    tmp_path: Path,
) -> None:
    dependency(tmp_path, name="encoder", source=ENCODER)
    dependency(
        tmp_path,
        name="records",
        source=RECORD,
        extra='encoder = { path = "../encoder" }\n',
    )
    dependency(
        tmp_path,
        name="caller",
        source=CALLS,
        extra='records = { path = "../records" }\n',
    )
    given = real(tmp_path / "caller", tools=SUBPROCESSES)
    verdict = completed(checked(given))
    numbers = FrozenList.of(
        item for item in verdict.findings if item.rule == "numeric-choice"
    )
    expected = FrozenOrderedDict.of({
        5: ("one", 5),
        8: ("two", 6),
        10: ("three", 9),
        11: ("four", 11),
        12: ("five", 6),
    })
    assert FrozenList.of(item.line for item in numbers) == FrozenList.of(
        expected
    )
    for finding in numbers:
        assert finding.line is not None
        pair = expected.get(finding.line)
        assert pair is not None
        key, source = pair
        assert f"`{key}`" in finding.message
        assert "`bytes`" in finding.message
        assert f"line {source}, column " in finding.message
