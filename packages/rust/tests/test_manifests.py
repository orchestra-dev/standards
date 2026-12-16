from typing import Final
lazy from pathlib import Path, PurePosixPath

from checks.base.schema import EMPTY_MAPPING
from standards_testkit.helpers import ok
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err

from standards_rust.languages.manifests import described
from standards_rust.rules.cargo import (
    CargoDependency,
    MetadataPayload,
    PackageMetadata,
    PackagePayload,
    StandardsMetadata,
    TargetPayload,
)

WORKSPACE: Final = """\
[workspace]
members = ["crates/*", "tool"]

[workspace.dependencies]
shared = { path = "crates/shared" }
serde = "1"

[workspace.package]
publish = false
"""
APP: Final = """\
[package]
name = "my-app"
publish = { workspace = true }

[package.metadata.standards]
layer = "shell"

[[bin]]
name = "extra"
path = "cli/extra.rs"

[[bin]]
name = "second"

[[bin]]
name = "renamed"
path = "src/main.rs"

[dependencies]
shared = { workspace = true }
serde = { workspace = true }
local = { path = "../local" }
named = "2"

[dev-dependencies]
helper = { path = "../../helper", version = "1" }

[target.'cfg(unix)'.build-dependencies]
unix = { path = "../unix" }
"""


def packaged(tmp_path: Path, **environment: str) -> MetadataPayload:
    found = described(str(tmp_path), environment=environment)
    assert found is not None
    return ok(found)


def by_name(found: MetadataPayload) -> FrozenOrderedDict[str, PackagePayload]:
    return FrozenOrderedDict.of({
        package.name: package for package in found.packages
    })


def test_a_folder_without_a_manifest_is_described_by_nothing(
    tmp_path: Path,
) -> None:
    assert described(str(tmp_path), environment=EMPTY_MAPPING) is None


def test_an_unreadable_manifest_is_malformed(tmp_path: Path) -> None:
    write(tmp_path, files=FrozenOrderedDict.of({"Cargo.toml": "not toml ["}))
    assert isinstance(described(str(tmp_path), environment=EMPTY_MAPPING), Err)
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "Cargo.toml": "[package]\nversion = '1'\n"
        }),
    )
    found = described(str(tmp_path), environment=EMPTY_MAPPING)
    assert isinstance(found, Err)
    assert "names no package" in found.error.message
    _ = (tmp_path / "Cargo.toml").write_bytes(b"[package]\n\xff")
    corrupt = described(str(tmp_path), environment=EMPTY_MAPPING)
    assert isinstance(corrupt, Err)
    assert f"{tmp_path / 'Cargo.toml'} is not UTF-8" in corrupt.error.message
    assert "at byte 10" in corrupt.error.message


def test_a_lone_package_is_its_own_workspace_with_its_targets(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "Cargo.toml": '[package]\nname = "solo-crate"\n',
            "src/lib.rs": "",
            "src/main.rs": "",
            "src/bin/tool.rs": "",
            "src/bin/nested/main.rs": "",
            "src/bin/notes.txt": "",
            "tests/it.rs": "",
            "examples/demo/main.rs": "",
            "benches/speed.rs": "",
            "build.rs": "",
        }),
    )
    found = packaged(tmp_path)
    root = tmp_path.as_posix()
    assert (found.workspace_root, found.target_directory) == (
        root,
        f"{root}/target",
    )
    (package,) = found.packages
    assert package.manifest_path == PurePosixPath(f"{root}/Cargo.toml")
    assert (package.metadata, package.publish, package.dependencies) == (
        None,
        None,
        (),
    )
    assert package.targets == (
        TargetPayload(
            name="solo_crate",
            src_path=PurePosixPath(f"{root}/src/lib.rs"),
            kind=FrozenList(("lib",)),
        ),
        TargetPayload(
            name="solo-crate",
            src_path=PurePosixPath(f"{root}/src/main.rs"),
            kind=FrozenList(("bin",)),
        ),
        TargetPayload(
            name="nested",
            src_path=PurePosixPath(f"{root}/src/bin/nested/main.rs"),
            kind=FrozenList(("bin",)),
        ),
        TargetPayload(
            name="tool",
            src_path=PurePosixPath(f"{root}/src/bin/tool.rs"),
            kind=FrozenList(("bin",)),
        ),
        TargetPayload(
            name="demo",
            src_path=PurePosixPath(f"{root}/examples/demo/main.rs"),
            kind=FrozenList(("example",)),
        ),
        TargetPayload(
            name="it",
            src_path=PurePosixPath(f"{root}/tests/it.rs"),
            kind=FrozenList(("test",)),
        ),
        TargetPayload(
            name="speed",
            src_path=PurePosixPath(f"{root}/benches/speed.rs"),
            kind=FrozenList(("bench",)),
        ),
        TargetPayload(
            name="build-script-build",
            src_path=PurePosixPath(f"{root}/build.rs"),
            kind=FrozenList(("custom-build",)),
        ),
    )


def test_a_manifest_can_name_and_turn_off_its_targets(tmp_path: Path) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "Cargo.toml": (
                '[package]\nname = "p"\nautobins = false\nautotests = false\n'
                'build = "gen.rs"\n[lib]\nname = "core_lib"\npath = "x.rs"\n'
                'crate-type = ["rlib", "cdylib"]\n[[test]]\nname = "it"\n'
                '[[example]]\npath = "examples/show.rs"\nproc-macro = true\n'
            ),
            "src/main.rs": "",
            "tests/other.rs": "",
        }),
    )
    found = packaged(tmp_path, CARGO_TARGET_DIR="out")
    root = tmp_path.as_posix()
    assert found.target_directory == f"{root}/out"
    (package,) = found.packages
    assert package.targets == (
        TargetPayload(
            name="core_lib",
            src_path=PurePosixPath(f"{root}/x.rs"),
            kind=FrozenList(("rlib", "cdylib")),
        ),
        TargetPayload(
            name="show",
            src_path=PurePosixPath(f"{root}/examples/show.rs"),
            kind=FrozenList(("proc-macro",)),
        ),
        TargetPayload(
            name="it",
            src_path=PurePosixPath(f"{root}/tests/it.rs"),
            kind=FrozenList(("test",)),
        ),
        TargetPayload(
            name="build-script-build",
            src_path=PurePosixPath(f"{root}/gen.rs"),
            kind=FrozenList(("custom-build",)),
        ),
    )
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "Cargo.toml": '[package]\nname = "p"\nautolib = false\nbuild = false\n',
        }),
    )
    write(
        tmp_path, files=FrozenOrderedDict.of({"src/lib.rs": "", "build.rs": ""})
    )
    (bare,) = packaged(tmp_path).packages
    assert bare.targets == (
        TargetPayload(
            name="p",
            src_path=PurePosixPath(f"{root}/src/main.rs"),
            kind=FrozenList(("bin",)),
        ),
        TargetPayload(
            name="other",
            src_path=PurePosixPath(f"{root}/tests/other.rs"),
            kind=FrozenList(("test",)),
        ),
    )


def test_a_workspace_lists_its_members_with_their_path_dependencies(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "Cargo.toml": WORKSPACE,
            "crates/app/Cargo.toml": APP,
            "crates/app/cli/extra.rs": "",
            "crates/app/src/main.rs": "",
            "crates/shared/Cargo.toml": (
                '[package]\nname = "shared"\npublish = ["mine"]\n'
                "[package.metadata.standards]\n"
            ),
            "crates/notes/README.md": "",
            "tool/Cargo.toml": '[package]\nname = "tool"\npublish = false\n',
        }),
    )
    root = tmp_path.as_posix()
    packages = by_name(packaged(tmp_path))
    assert FrozenList(packages) == ("my-app", "shared", "tool")
    app = packages.get("my-app")
    assert app is not None
    assert app.metadata == PackageMetadata(
        standards=StandardsMetadata(layer="shell"),
    )
    assert app.publish == ()
    assert app.dependencies == (
        CargoDependency(path=PurePosixPath(f"{root}/crates/shared")),
        CargoDependency(path=PurePosixPath(f"{root}/crates/local")),
        CargoDependency(path=PurePosixPath(f"{root}/helper")),
        CargoDependency(path=PurePosixPath(f"{root}/crates/unix")),
    )
    assert app.targets == (
        TargetPayload(
            name="extra",
            src_path=PurePosixPath(f"{root}/crates/app/cli/extra.rs"),
            kind=FrozenList(("bin",)),
        ),
        TargetPayload(
            name="second",
            src_path=PurePosixPath(f"{root}/crates/app/src/bin/second.rs"),
            kind=FrozenList(("bin",)),
        ),
        TargetPayload(
            name="renamed",
            src_path=PurePosixPath(f"{root}/crates/app/src/main.rs"),
            kind=FrozenList(("bin",)),
        ),
    )
    shared = packages.get("shared")
    assert shared is not None
    assert shared.metadata == PackageMetadata(
        standards=StandardsMetadata(layer=None),
    )
    assert FrozenList(shared.publish or ()) == ("mine",)
    tool = packages.get("tool")
    assert tool is not None
    assert tool.publish == ()
