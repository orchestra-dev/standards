from dataclasses import replace
from pathlib import PurePosixPath
from typing import Final, final
lazy from pathlib import Path

import checks.runtime.git
import pytest
from checks.base.values import Failed, Skipped
from checks.runtime.process import SUBPROCESSES
from standards_testkit.helpers import GIT
from standards_testkit.shells import checked, real
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.record import record


@final
@record
class Case:
    files: FrozenOrderedDict[PurePosixPath, str]
    findings: FrozenList[str]
    dependencies: str = ""


LIBRARY: Final = PurePosixPath("src/lib.rs")
PASSING_SOURCE: Final = PurePosixPath("src/pass.rs")
FAILING_SOURCE: Final = PurePosixPath("src/fail.rs")
MODULES: Final = "pub mod fail;\npub mod pass;\n"
MANIFEST: Final = """[package]
name = "{name}"
version = "0.1.0"
edition = "2024"
description = "A case of the Rust profile"
license = "MIT"
repository = "https://example.com/cases"
readme = false
keywords = ["case"]
categories = ["development-tools"]
publish = false

[dependencies]
{dependencies}"""

CASES: Final = FrozenOrderedDict.of({
    "pub": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: (
                "mod fail;\nmod pass;\n\n"
                "pub const fn seen(seq: u64) -> u64 {\n"
                "    pass::seen(seq) + fail::seen(seq)\n}\n"
            ),
            PASSING_SOURCE: "pub(crate) const fn seen(seq: u64) -> u64 {\n    seq\n}\n",
            FAILING_SOURCE: "pub const fn seen(seq: u64) -> u64 {\n    seq\n}\n",
        }),
        findings=FrozenList(("src/fail.rs:1: unreachable_pub",)),
    ),
    "shadow": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub const fn sizes(name: &str, other: &str) -> usize {\n"
                "    let first = name.len();\n"
                "    let second = other.len();\n"
                "    first + second\n}\n"
            ),
            FAILING_SOURCE: (
                "pub const fn sizes(name: &str, other: &str) -> usize {\n"
                "    let size = name.len();\n"
                "    let first = size;\n"
                "    let size = other.len();\n"
                "    first + size\n}\n"
            ),
        }),
        findings=FrozenList(("src/fail.rs:4: clippy::shadow_unrelated",)),
    ),
    "catch-all": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: (
                f"{MODULES}\npub enum Light {{\n"
                "    Red,\n    Amber,\n    Green,\n}\n"
            ),
            PASSING_SOURCE: (
                "use crate::Light;\n\n"
                "pub const fn wait(light: &Light) -> u8 {\n"
                "    match light {\n"
                "        Light::Red => 3,\n"
                "        Light::Amber => 1,\n"
                "        Light::Green => 0,\n"
                "    }\n}\n"
            ),
            FAILING_SOURCE: (
                "use crate::Light;\n\n"
                "pub const fn wait(light: &Light) -> u8 {\n"
                "    match light {\n"
                "        Light::Red => 3,\n"
                "        _ => 0,\n"
                "    }\n}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:6: clippy::wildcard_enum_match_arm",
        )),
    ),
    "discard": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "use std::fmt::Write as _;\n\n"
                "pub fn note(text: &mut String) {\n"
                '    let _ = writeln!(text, "done");\n}\n'
            ),
            FAILING_SOURCE: (
                "use std::fmt::Write as _;\n\n"
                "pub fn note(text: &mut String) {\n"
                '    writeln!(text, "done").ok();\n}\n'
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:4: clippy::unused_result_ok",
            "src/fail.rs:4: unused_results",
        )),
    ),
    "choose": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub fn sized(size: Option<u8>) -> u32 {\n"
                "    match size {\n"
                "        Some(value) => u32::from(value),\n"
                "        None => 0,\n"
                "    }\n}\n"
            ),
            FAILING_SOURCE: (
                "pub fn sized(size: Option<u8>, parsed: Result<u8, u8>) -> Vec<u32> {\n"
                "    let small = u32::from(size.is_some_and(|value| value < 2));\n"
                "    vec![\n"
                "        size.map_or(0, u32::from),\n"
                "        size.map_or_else(u32::default, u32::from),\n"
                "        u32::from(size.unwrap_or_else(|| u8::try_from(small).unwrap_or(0))),\n"
                "        small,\n"
                "        u32::from(size.is_none_or(|value| value > 2)),\n"
                "        parsed.map_or(0, u32::from),\n"
                "        parsed.map_or_else(u32::from, u32::from),\n"
                "        u32::from(parsed.unwrap_or_else(|value| value / 2)),\n"
                "        u32::from(parsed.is_ok_and(|value| value > 2)),\n"
                "        u32::from(parsed.is_err_and(|value| value > 2)),\n"
                "        (small > 1).then_some(small).into_iter().sum(),\n"
                "        (small > 2).then(|| small * 2).into_iter().sum(),\n"
                "    ]\n}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:2: clippy::disallowed_methods",
            "src/fail.rs:4: clippy::disallowed_methods",
            "src/fail.rs:5: clippy::disallowed_methods",
            "src/fail.rs:6: clippy::disallowed_methods",
            "src/fail.rs:8: clippy::disallowed_methods",
            "src/fail.rs:9: clippy::disallowed_methods",
            "src/fail.rs:10: clippy::disallowed_methods",
            "src/fail.rs:11: clippy::disallowed_methods",
            "src/fail.rs:12: clippy::disallowed_methods",
            "src/fail.rs:13: clippy::disallowed_methods",
            "src/fail.rs:14: clippy::disallowed_methods",
            "src/fail.rs:15: clippy::disallowed_methods",
        )),
    ),
    "for": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "use std::fmt::{self, Write};\n\n"
                "pub fn record(sizes: &[u8], meter: &mut Vec<u8>) {\n"
                "    for size in sizes {\n"
                "        meter.push(*size);\n"
                "    }\n}\n\n"
                "pub fn show(sizes: &[u8], out: &mut impl Write) -> fmt::Result {\n"
                "    for size in sizes {\n"
                '        write!(out, "{size}")?;\n'
                "    }\n"
                "    Ok(())\n}\n"
            ),
            FAILING_SOURCE: (
                "use std::fmt::{self, Write};\n\n"
                "pub fn record(sizes: &[u8], meter: &mut Vec<u8>) {\n"
                "    sizes.iter().for_each(|size| meter.push(*size));\n}\n\n"
                "pub fn show(sizes: &[u8], out: &mut impl Write) -> fmt::Result {\n"
                '    sizes.iter().try_for_each(|size| write!(out, "{size}"))\n}\n'
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:4: clippy::disallowed_methods",
            "src/fail.rs:4: clippy::needless_for_each",
            "src/fail.rs:8: clippy::disallowed_methods",
        )),
    ),
    "split-at": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub const fn head(bytes: &[u8]) -> &[u8] {\n"
                "    match bytes.split_at_checked(2) {\n"
                "        Some((head, _)) => head,\n"
                "        None => bytes,\n"
                "    }\n}\n"
            ),
            FAILING_SOURCE: (
                "pub const fn head(bytes: &[u8]) -> &[u8] {\n"
                "    bytes.split_at(2).0\n}\n\n"
                "pub const fn word(text: &str) -> &str {\n"
                "    text.split_at(2).0\n}\n\n"
                "pub const fn clear(bytes: &mut [u8]) -> &mut [u8] {\n"
                "    bytes.split_at_mut(2).0\n}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:2: clippy::disallowed_methods",
            "src/fail.rs:6: clippy::disallowed_methods",
            "src/fail.rs:10: clippy::disallowed_methods",
        )),
    ),
    "readers": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub fn kind(message: &[u8]) -> Option<u16> {\n"
                "    let (kind, _) = message.split_at_checked(2)?;\n"
                "    Some(u16::from_be_bytes(kind.try_into().ok()?))\n}\n"
            ),
            FAILING_SOURCE: (
                "use bytes::Buf;\n\n"
                "pub fn kind(message: &[u8]) -> Option<u16> {\n"
                "    let mut header = message;\n"
                "    header.try_get_u16().ok()\n}\n\n"
                "pub fn len(mut header: &[u8]) -> u16 {\n"
                "    header.get_u16_le()\n}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:1: clippy::disallowed_types",
            "src/fail.rs:9: clippy::disallowed_methods",
        )),
        dependencies='bytes = "1"\n',
    ),
    "interior": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: "pub struct Shared {\n    pub count: u64,\n}\n",
            FAILING_SOURCE: (
                "pub struct Shared {\n"
                "    pub count: tokio::sync::Mutex<u64>,\n"
                "    pub names: tokio::sync::RwLock<u64>,\n"
                "    pub ready: tokio::sync::OnceCell<u64>,\n"
                "    pub size: parking_lot::Mutex<u64>,\n"
                "    pub seen: parking_lot::RwLock<u64>,\n"
                "    pub wake: std::sync::Condvar,\n"
                "}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:2: clippy::disallowed_types",
            "src/fail.rs:3: clippy::disallowed_types",
            "src/fail.rs:4: clippy::disallowed_types",
            "src/fail.rs:5: clippy::disallowed_types",
            "src/fail.rs:6: clippy::disallowed_types",
            "src/fail.rs:7: clippy::disallowed_types",
        )),
        dependencies=(
            'parking_lot = "0.12"\n'
            'tokio = { version = "1", default-features = false, features = ["sync"] }\n'
        ),
    ),
    "glob": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "use std::collections::BTreeSet;\n\n"
                "pub const fn names() -> BTreeSet<u8> {\n"
                "    BTreeSet::new()\n}\n"
            ),
            FAILING_SOURCE: (
                "use std::collections::*;\n"
                "use std::io::prelude::*;\n\n"
                "pub const fn names() -> BTreeSet<u8> {\n"
                "    BTreeSet::new()\n}\n\n"
                "pub fn flush(out: &mut impl Write) -> std::io::Result<()> {\n"
                "    out.flush()\n}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:1: clippy::wildcard_imports",
            "src/fail.rs:2: clippy::wildcard_imports",
        )),
    ),
    "depth": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub fn first(rows: &[Vec<u8>]) -> u8 {\n"
                "    for row in rows {\n"
                "        if let Some(cell) = row.first() {\n"
                "            return *cell;\n"
                "        }\n"
                "    }\n"
                "    0\n}\n"
            ),
            FAILING_SOURCE: (
                "pub fn first(rows: &[Vec<u8>]) -> u8 {\n"
                "    for row in rows {\n"
                "        for cell in row {\n"
                "            if *cell > 1 {\n"
                "                return *cell;\n"
                "            }\n"
                "        }\n"
                "    }\n"
                "    0\n}\n"
            ),
        }),
        findings=FrozenList(("src/fail.rs:4: clippy::excessive_nesting",)),
    ),
    "params": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub fn sum(first: u8, second: u8, third: u8, fourth: u8) -> u32 {\n"
                "    [first, second, third, fourth].into_iter().map(u32::from).sum()\n}\n"
            ),
            FAILING_SOURCE: (
                "pub fn sum(\n"
                "    first: u8,\n    second: u8,\n    third: u8,\n    fourth: u8,\n    fifth: u8,\n"
                ") -> u32 {\n"
                "    [first, second, third, fourth, fifth]\n"
                "        .into_iter()\n        .map(u32::from)\n        .sum()\n}\n"
            ),
        }),
        findings=FrozenList(("src/fail.rs:1: clippy::too_many_arguments",)),
    ),
    "bool": Case(
        files=FrozenOrderedDict.of({
            LIBRARY: MODULES,
            PASSING_SOURCE: (
                "pub enum Liveness {\n    Live,\n    Ended,\n}\n\n"
                "pub struct Session {\n    pub live: Liveness,\n}\n\n"
                "pub const fn watched(live: Vec<bool>) -> Vec<bool> {\n"
                "    live\n}\n"
            ),
            FAILING_SOURCE: (
                "pub struct Session {\n    pub live: bool,\n}\n\n"
                "pub const fn verbosity(verbose: bool) -> u8 {\n"
                "    if verbose { 2 } else { 1 }\n}\n"
            ),
        }),
        findings=FrozenList((
            "src/fail.rs:1: clippy::struct_excessive_bools",
            "src/fail.rs:5: clippy::fn_params_excessive_bools",
        )),
    ),
})


def root_name(path_text: str) -> str:
    root, _, _ = path_text.partition("/")
    return root


def git(directory: Path, *arguments: str) -> None:
    done = checks.runtime.git.git(GIT, *arguments, directory=str(directory))
    assert done.returncode == 0, done.stderr


def laid(project: Path) -> Path:
    members = ", ".join(f'"{name}"' for name in CASES)
    project.mkdir(parents=True)
    _ = (project / "Cargo.toml").write_text(
        f'[workspace]\nresolver = "3"\nmembers = [{members}]\n',
        newline="\n",
    )
    for name, case in CASES.items():
        crate = project / name
        (crate / "src").mkdir(parents=True)
        _ = (crate / "Cargo.toml").write_text(
            MANIFEST.format(name=name, dependencies=case.dependencies),
            newline="\n",
        )
        for path, text in case.files.items():
            _ = (crate / path).write_text(text, newline="\n")
    return project


@pytest.fixture(scope="module")
def crate_findings(
    tmp_path_factory: pytest.TempPathFactory,
) -> OrderedSequence[str]:
    project = laid(tmp_path_factory.mktemp("cases") / "project")
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(
        project,
        "-c",
        "user.name=case",
        "-c",
        "user.email=case@example.com",
        "commit",
        "-q",
        "-m",
        "cases",
    )
    given = real(project, tools=SUBPROCESSES)
    environment = given.environment | FrozenOrderedDict.of({
        "CARGO_INCREMENTAL": "1",
        "RUSTC_WRAPPER": "",
    })
    verdict = checked(
        "rust",
        check="lint",
        given=replace(given, environment=environment),
    )
    reason = (
        verdict.status.reason
        if isinstance(verdict.status, Failed | Skipped)
        else None
    )
    diagnosed = FrozenOrderedSet(
        root_name(found.path.as_posix())
        for found in verdict.findings
        if found.path is not None
    )
    unreached = sorted(
        FrozenOrderedSet(root_name(name) for name in verdict.unrun) - diagnosed
    )
    if reason is not None or unreached:
        detail = reason.text if reason is not None else ", ".join(unreached)
        pytest.fail(
            f"Clippy did not verify all cases: {detail}\nSee {given.logs / 'lint.log'}",
            pytrace=False,
        )
    return FrozenList(
        f"{found.path}:{found.line}: {found.rule}" for found in verdict.findings
    )


def test_every_finding_belongs_to_a_case(
    crate_findings: OrderedSequence[str],
) -> None:
    cases = FrozenList(f"{name}/src/" for name in CASES)
    assert [
        finding for finding in crate_findings if not finding.startswith(cases)
    ] == []


@pytest.mark.parametrize(("name", "case"), CASES.items())
def test_the_profile_reports_each_case_only_in_its_failing_file(
    name: str,
    case: Case,
    crate_findings: OrderedSequence[str],
) -> None:
    reported = sorted(
        finding.removeprefix(f"{name}/")
        for finding in crate_findings
        if finding.startswith(f"{name}/")
    )
    assert reported == sorted(case.findings)
