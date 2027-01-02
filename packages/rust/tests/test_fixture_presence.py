lazy from pathlib import Path

from checks.base.values import reason_of
from checks.runtime.process import SUBPROCESSES
from standards_testkit.shells import checked, real
from standards_testkit.worktrees import tracked_project
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from tests.crates import MANIFEST


def skipped_reads(root: Path, source: str) -> OrderedSequence[int | None]:
    project = tracked_project(
        root / "project",
        files=FrozenOrderedDict.of({
            "Cargo.toml": MANIFEST,
            "src/lib.rs": source,
        }),
    )
    result = checked(
        "rust", check="rules", given=real(project, tools=SUBPROCESSES)
    )
    assert reason_of(result.status) is None
    return FrozenList.of(
        row.line for row in result.findings if row.rule == "required-fixture"
    )


def test_selected_tests_must_attempt_their_reads(tmp_path: Path) -> None:
    source = """\
use std::{fs::read_to_string as load, path::Path};

#[test]
fn documents() -> std::io::Result<()> {
    let root = Path::new(".");
    if !root.join("other/Cargo.toml").is_file() { return Ok(()); }
    for file in ["first", "second"] {
        let text = load(root.join(file))?;
        assert_ne!(text, "");
    }
    Ok(())
}

#[test]
fn entries() {
    let folder = Path::new("docs");
    let present = folder.join("marker").is_file();
    let missing = !folder.is_dir() && !present;
    if missing { return; }
    for file in folder.read_dir().unwrap() {
        let _ = file.unwrap();
    }
}

#[test]
fn bytes() {
    if !Path::exists(Path::new("data")) { return () }
    let _ = std::fs::read("data").unwrap();
}

#[test]
fn opened() -> std::io::Result<()> {
    let absent = !Path::new("data").exists();
    if absent { return std::result::Result::Ok(()); }
    std::fs::File::open("data")?;
    Ok(())
}

#[test]
#[ignore = "the document job selects this test"]
fn ignored() -> std::io::Result<()> {
    let root = Path::new("docs");
    if !root.exists() || !root.is_dir() { return Ok(()); }
    std::fs::read_dir(root).map(drop)
}
"""
    assert skipped_reads(tmp_path, source) == (6, 19, 27, 34, 43)


def test_require_a_real_test_path_success_and_later_read(
    tmp_path: Path,
) -> None:
    source = """\
use std::{fs, path::Path};

pub fn helper() {
    if !Path::new("file").exists() { return; }
    let _ = fs::read("file");
}

struct Marker;
impl Marker { fn exists(&self) -> bool { false } }

#[test]
fn custom_marker() {
    if !Marker.exists() { return; }
    let _ = fs::read("file");
}

#[test]
fn custom_reader() {
    fn read(_: &str) {}
    if !Path::new("file").exists() { return; }
    read("file");
}

#[test]
#[should_panic]
fn must_panic() {
    if !Path::new("file").exists() { return; }
    let _ = fs::read("file").unwrap();
    panic!();
}

#[test]
fn missing_is_failure() -> Result<(), String> {
    if !Path::new("file").is_file() { return Err(String::new()); }
    let _ = fs::read("file");
    Ok(())
}

#[test]
fn previous_read() {
    let _ = fs::read("file");
    if !Path::new("marker").exists() { return; }
    let deferred = || fs::read("other");
    drop(deferred);
}

#[test]
fn mutable_condition() {
    let mut absent = !Path::new("file").exists();
    absent = false;
    if absent { return; }
    let _ = fs::read("file");
}

#[test]
fn generated() {
    macro_rules! skip { () => { if !Path::new("file").exists() { return; } }; }
    skip!();
    let _ = fs::read("file");
}

#[test]
fn another_choice() {
    if Path::new("file").is_file() { return; }
    if !Path::new("file").exists() && std::env::consts::OS == "linux" { return; }
    let _ = fs::read("file");
}

#[test]
fn optional_input() -> std::io::Result<()> {
    match fs::read("optional") {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error),
        Ok(bytes) => { assert_ne!(bytes.len(), 0); Ok(()) }
    }
}
"""
    assert skipped_reads(tmp_path, source) == ()


def test_an_existing_let_else_skip_is_still_reported_once(
    tmp_path: Path,
) -> None:
    source = """\
#[test]
fn reads() {
    let Ok(bytes) = std::fs::read("data") else { return; };
    assert_ne!(bytes.len(), 0);
}
"""
    assert skipped_reads(tmp_path, source) == (3,)
