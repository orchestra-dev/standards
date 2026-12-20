from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

from checks.base.schema import EMPTY_MAPPING
from checks.base.values import Outcome
from standards_testkit.fixes import assert_findings_name_the_fix
from standards_testkit.helpers import entry, excepted, ok
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)

from standards_rust.rules.core_crates import (
    BUILDS_NO_STD,
    NO_POINTER,
    TESTS_ONLY,
    UNCONDITIONAL,
    libraries,
    run,
    sources_of,
)
from standards_rust.rules.verdicts import RunCompletion
from tests.texts import core_run, read_metadata

ROOT: Final = "C:\\work"
CORE_ROOT: Final = "core/src/lib.rs"
SHELL_ROOT: Final = "io/src/lib.rs"


def package(
    name: str,
    kind: str,
    layer: str | None = None,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "name": name,
        "manifest_path": f"{ROOT}\\{name}\\Cargo.toml",
        "targets": FrozenList((
            FrozenOrderedDict.of({
                "kind": FrozenList((kind,)),
                "src_path": f"{ROOT}\\{name}\\src\\lib.rs",
            }),
            FrozenOrderedDict.of({
                "kind": FrozenList(("test",)),
                "src_path": f"{ROOT}\\{name}\\tests\\it.rs",
            }),
        )),
        "metadata": FrozenOrderedDict.of({
            "standards": FrozenOrderedDict.of({"layer": layer}),
        })
        if layer is not None
        else None,
    })


METADATA: Final = dumps(
    FrozenOrderedDict.of({
        "workspace_root": ROOT,
        "packages": FrozenList((
            package("core", "lib"),
            package("io", "lib", layer="shell"),
            package("app", "bin"),
        )),
    }),
    default=dict,
)
FILES: Final = (CORE_ROOT, "core/src/a.rs", "core/README.md", SHELL_ROOT)
CLEAN: Final = "#![no_std]\n"


def diagnostic(
    message: str,
    *,
    level: str = "warning",
    code: str | None = "clippy::disallowed_types",
    owner: str = "core",
    file: str | None = CORE_ROOT,
) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-message",
            "target": FrozenOrderedDict.of({
                "src_path": f"{ROOT}\\{owner}\\src\\lib.rs",
            }),
            "message": FrozenOrderedDict.of({
                "level": level,
                "message": message,
                "code": FrozenOrderedDict.of({"code": code})
                if code is not None
                else None,
                "spans": FrozenList((
                    FrozenOrderedDict.of({
                        "file_name": file,
                        "line_start": 7,
                        "is_primary": True,
                    }),
                ))
                if file is not None
                else FrozenList(),
            }),
        }),
        default=dict,
    )


def core(
    texts: OrderedMapping[str, str],
    files: Iterable[str] = FILES,
    *,
    completed: RunCompletion = RunCompletion.INCOMPLETE,
) -> Outcome:
    paths = FrozenList(map(PurePosixPath, files))
    metadata = read_metadata(texts.get("m.json"))
    found = libraries(metadata)
    sources = FrozenOrderedDict.of({
        path: texts.get(path.as_posix(), "")
        for path in sources_of(found, files=paths)
        if path.as_posix() in texts
    })
    ran = core_run(metadata, texts.get("d.jsonl"), completed=completed)
    result = run(
        ran,
        found=found,
        files=paths,
        sources=sources,
        exceptions=excepted(texts),
    )
    return ok(
        result,
    )


def checked(
    *diagnostics: str,
    root: str = CLEAN,
    other: str = "",
    exceptions: str | None = None,
) -> Outcome:
    texts = FrozenOrderedDict.of({
        "m.json": METADATA,
        "d.jsonl": "\n".join(diagnostics),
        CORE_ROOT: root,
        "core/src/a.rs": other,
        **(
            FrozenOrderedDict.of({"exceptions.toml": exceptions})
            if exceptions is not None
            else EMPTY_MAPPING
        ),
    })
    outcome = core(texts)
    assert_findings_name_the_fix(outcome)
    return outcome


def test_the_core_sources_are_the_core_files_the_metadata_names() -> None:
    found = libraries(read_metadata(METADATA))
    paths = map(PurePosixPath, FILES)
    assert FrozenList(sources_of(found, files=paths)) == (
        PurePosixPath(CORE_ROOT),
        PurePosixPath("core/src/a.rs"),
    )


def test_a_clean_core_passes() -> None:
    finished = dumps(
        FrozenOrderedDict.of({"reason": "build-finished"}), default=dict
    )
    assert checked(
        finished,
        "noise",
    ) == (Outcome(lines=FrozenList(("no_std: core",))))
    empty = dumps(
        FrozenOrderedDict.of({
            "workspace_root": ROOT,
            "packages": FrozenList(),
        }),
        default=dict,
    )
    assert core(FrozenOrderedDict.of({"m.json": empty}), ()) == Outcome(
        lines=FrozenList(("no libraries",)),
    )


def test_the_root_declares_no_std_unconditionally() -> None:
    assert checked(root="#![cfg_attr(not(test), no_std)]\n").status == 0
    assert (
        checked(root="// #![no_std]\n#![no_std] // pure // core\n").status == 0
    )
    for root in ("", '#![cfg_attr(not(target_os = "none"), no_std)]\n'):
        assert checked(root=root).lines == (
            f"{CORE_ROOT}:1: {UNCONDITIONAL}",
            "Found 1 issues",
        )
    (finding,) = checked(root="").findings
    assert finding.rule == "core"


def test_std_is_for_tests_only() -> None:
    allowed = "#[cfg(test)]\n\nextern crate std;\n#[cfg(test)] extern crate std;\n// extern crate std;\n"
    assert checked(other=allowed).status == 0
    run_part = '#[cfg(feature = "std")]\nextern crate std as host;\n'
    assert checked(other=run_part).lines == (
        f"core/src/a.rs:2: {TESTS_ONLY}",
        "Found 1 issues",
    )
    apart = "#[cfg(test)]\nfn f() {}\nextern crate std;\n"
    first_line, *_ = checked(other=apart).lines
    assert first_line == f"core/src/a.rs:3: {TESTS_ONLY}"
    first = "extern crate std;\nfn f() {}\n#[cfg(test)]\n"
    first_finding, *_ = checked(other=first).lines
    assert first_finding == f"core/src/a.rs:1: {TESTS_ONLY}"


def test_core_libraries_use_no_pointers() -> None:
    box = diagnostic("use of a disallowed type `alloc::boxed::Box`")
    assert checked(box, box).lines == (
        f"{CORE_ROOT}:7: uses `alloc::boxed::Box`; fix: {NO_POINTER}",
        "Found 1 issues",
    )
    ignored = (
        diagnostic("use of a disallowed type `alloc::rc::Rc`", owner="io"),
        diagnostic("use of a disallowed type `core::cell::Cell`"),
        diagnostic("use of `alloc::sync::Arc`", code="clippy::other"),
        diagnostic("use of a disallowed type", code=None),
        diagnostic("use of a disallowed type `alloc::sync::Arc`", file=None),
    )
    assert checked(*ignored).status == 0


def test_diagnostics_after_a_compiled_artifact_are_read() -> None:
    artifact = dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-artifact",
            "manifest_path": f"{ROOT}\\core\\Cargo.toml",
        }),
        default=dict,
    )
    box = diagnostic("use of a disallowed type `alloc::boxed::Box`")
    assert checked(artifact, box).lines == (
        f"{CORE_ROOT}:7: uses `alloc::boxed::Box`; fix: {NO_POINTER}",
        "Found 1 issues",
    )


def test_a_box_exception_covers_a_file() -> None:
    arc = diagnostic("use of a disallowed type `alloc::sync::Arc`")
    assert checked(arc, exceptions=entry(CORE_ROOT, rule="box")).status == 0
    assert checked(arc, exceptions=entry(CORE_ROOT, rule="api")).status == 1


def test_build_errors_are_reported() -> None:
    error = diagnostic(
        "can't find crate for `std`",
        level="error",
        code="E0463",
    )
    assert checked(error).lines == (
        f"{CORE_ROOT}:7: can't find crate for `std`; fix: {BUILDS_NO_STD}",
        "Found 1 issues",
    )
    assert checked(diagnostic("aborting", level="error", file=None)).status == 0
    unsourced = diagnostic(
        "can't find crate for `std`",
        level="error",
        file="clippy.toml",
    )
    first_line, *_ = checked(unsourced).lines
    assert first_line == (
        f"{CORE_ROOT}:1: can't find crate for `std`; fix: {BUILDS_NO_STD}"
    )
    lineless = error.replace('"line_start": 7', '"line_start": null')
    lineless_line, *_ = checked(lineless).lines
    assert lineless_line == (
        f"{CORE_ROOT}:0: can't find crate for `std`; fix: {BUILDS_NO_STD}"
    )


def test_findings_sort_by_line() -> None:
    text = "\nextern crate std;" + "\n" * 9 + "extern crate std;\n"
    assert checked(other=text).lines == (
        f"core/src/a.rs:2: {TESTS_ONLY}",
        f"core/src/a.rs:11: {TESTS_ONLY}",
        "Found 2 issues",
    )


def test_every_core_library_is_named() -> None:
    metadata = dumps(
        FrozenOrderedDict.of({
            "workspace_root": ROOT,
            "packages": FrozenList((
                package("core", "lib"),
                package("wire", "rlib"),
            )),
        }),
        default=dict,
    )
    texts = FrozenOrderedDict.of({
        "m.json": metadata,
        CORE_ROOT: CLEAN,
        "wire/src/lib.rs": CLEAN,
    })
    assert core(texts, ()).lines == ("no_std: core wire",)


def test_a_completed_core_check_reports_a_stale_box_exception() -> None:
    texts = FrozenOrderedDict.of({
        "m.json": METADATA,
        "d.jsonl": "",
        CORE_ROOT: CLEAN,
        "exceptions.toml": entry("core/**/*.rs", rule="box"),
    })
    completed = core(texts, completed=RunCompletion.COMPLETE)
    first, *_ = completed.lines
    assert completed.status == 1
    assert "exceptions.toml (core/**/*.rs, box)" in first
    assert core(texts).status == 0
    rc = diagnostic("use of a disallowed type `alloc::rc::Rc`")
    assert (
        core(
            texts | FrozenOrderedDict.of({"d.jsonl": rc}),
            completed=RunCompletion.COMPLETE,
        ).status
        == 0
    )


def test_a_completed_core_check_leaves_other_rules_exceptions_alone() -> None:
    texts = FrozenOrderedDict.of({
        "m.json": METADATA,
        "d.jsonl": "",
        CORE_ROOT: CLEAN,
        "exceptions.toml": entry("core/**/*.rs", rule="api"),
    })
    assert core(texts, completed=RunCompletion.COMPLETE).status == 0
