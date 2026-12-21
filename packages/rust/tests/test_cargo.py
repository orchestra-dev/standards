from json import dumps
from pathlib import PurePosixPath, PureWindowsPath
from typing import Final

import pytest
from checks.base.values import reach
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)
from std.result import Err

from standards_rust.rules import cargo
from standards_rust.rules.cargo import (
    Artifact,
    Package,
    PackagePayload,
    Publication,
    dependencies,
    dependents,
    metadata_of,
    owned,
    owner,
    package_of,
    relative,
    workspace,
)
from tests.texts import cargo_known, cargo_records, metadata, read_metadata

ROOT: Final = "C:\\work"
SOURCELESS: Final = (
    '{"packages":[{"name":"lost","manifest_path":"/work/Cargo.toml",'
    '"targets":[{"name":"lost","kind":["lib"]}]}]}'
)


def member(
    name: str,
    *dependencies: str,
    path: PureWindowsPath | None = None,
) -> FrozenOrderedDict[str, object]:
    folder = path if path is not None else PureWindowsPath("crates") / name
    return FrozenOrderedDict.of({
        "name": name,
        "manifest_path": str(PureWindowsPath(ROOT) / folder / "Cargo.toml"),
        "dependencies": FrozenList((
            FrozenOrderedDict.of({"name": "serde", "path": None}),
            *(
                FrozenOrderedDict.of({
                    "name": dependency,
                    "path": f"{ROOT}\\crates\\{dependency}",
                })
                for dependency in dependencies
            ),
        )),
    })


METADATA: Final = dumps(
    FrozenOrderedDict.of({
        "workspace_root": ROOT,
        "packages": FrozenList((
            member("proto"),
            member("client", "proto"),
            member("home", "proto"),
            member("daemon", "home", "client"),
            member("conductord", "daemon"),
            member("app", "client"),
        )),
    }),
    default=dict,
)


def members() -> FrozenList[Package]:
    return workspace(read_metadata(METADATA))


def test_workspace_reads_members_and_their_path_dependencies() -> None:
    assert members()[:2] == (
        Package(name="proto", path=PurePosixPath("crates/proto")),
        Package(
            name="client",
            path=PurePosixPath("crates/client"),
            dependencies=FrozenList(("proto",)),
        ),
    )
    daemon = next(package for package in members() if package.name == "daemon")
    assert daemon.dependencies == ("home", "client")


def test_a_root_package_and_an_outside_member() -> None:
    metadata = FrozenOrderedDict.of({
        "workspace_root": "/work",
        "packages": FrozenList((
            FrozenOrderedDict.of({
                "name": "root",
                "manifest_path": "/work/Cargo.toml",
            }),
            FrozenOrderedDict.of({
                "name": "far",
                "manifest_path": "/elsewhere/far/Cargo.toml",
            }),
        )),
    })
    decoded = read_metadata(dumps(metadata, default=dict))
    packages = workspace(decoded)
    assert packages == (
        Package(name="root", path=PurePosixPath()),
        Package(name="far", path=PurePosixPath("/elsewhere/far")),
    )
    root, far = packages
    assert owner(PurePosixPath("src/main.rs"), packages=(root, far)) == root
    assert owner(
        PurePosixPath("crates/x/src/lib.rs"),
        packages=(root, Package(name="x", path=PurePosixPath("crates/x"))),
    ) == (Package(name="x", path=PurePosixPath("crates/x")))
    assert owner(PurePosixPath("src/main.rs"), packages=(far,)) is None


def test_dependents_close_over_reverse_dependencies_in_order() -> None:
    assert dependents(FrozenOrderedSet(("home",)), packages=members()) == (
        FrozenOrderedSet(("home", "daemon", "conductord"))
    )
    assert dependents(
        FrozenOrderedSet(("conductord",)),
        packages=members(),
    ) == (FrozenOrderedSet(("conductord",)))


def test_dependencies_close_over_dependencies_in_order() -> None:
    assert dependencies(
        FrozenOrderedSet(("conductord",)),
        packages=members(),
    ) == (FrozenOrderedSet(("conductord", "daemon", "home", "client", "proto")))
    assert dependencies(FrozenOrderedSet(("proto",)), packages=members()) == (
        FrozenOrderedSet(("proto",))
    )


def test_owned_files_are_every_file_in_a_package_s_folder() -> None:
    assert (
        owned(PurePosixPath("crates/home/src/lib.rs"), packages=members())
        == "home"
    )
    assert (
        owned(PurePosixPath("crates/home/README.md"), packages=members())
        == "home"
    )
    assert (
        owned(PurePosixPath("crates/home/Cargo.toml"), packages=members())
        == "home"
    )
    assert (
        owned(
            PurePosixPath("crates/home/src/flow/test-flow.toml"),
            packages=members(),
        )
        == "home"
    )
    assert not owned(PurePosixPath("tools/check.sh"), packages=members())


def test_reach_follows_edges_and_keeps_names_without_any() -> None:
    edges = FrozenOrderedDict.of({"a": ("b",), "b": ("c", "a")})
    assert reach(FrozenOrderedSet(("a",)), edges=edges) == FrozenOrderedSet((
        "a",
        "b",
        "c",
    ))
    assert reach(FrozenOrderedSet(("x",)), edges=edges) == FrozenOrderedSet((
        "x",
    ))


def test_relative_points_to_the_current_directory_at_root_and_is_whole_outside_it() -> (
    None
):
    assert relative(
        PurePosixPath("C:\\work\\src\\lib.rs"), root=PurePosixPath("C:\\work")
    ) == PurePosixPath("src/lib.rs")
    assert (
        relative(PurePosixPath("/work/"), root=PurePosixPath("/work"))
        == PurePosixPath()
    )
    assert relative(
        PurePosixPath("/elsewhere/x.rs"), root=PurePosixPath("/work")
    ) == PurePosixPath("/elsewhere/x.rs")


def test_cargo_records_accept_artifacts_amid_mixed_output() -> None:
    lines = (
        "    Checking core v0.1.0",
        "{tool output}",
        '{"reason":"build-finished","success":true}',
        '  {"reason":"compiler-artifact","manifest_path":"/work/Cargo.toml","target":{"kind":["lib"]}}',
    )
    assert FrozenList(cargo_records(lines)) == (
        Artifact(manifest_path=PurePosixPath("/work/Cargo.toml")),
    )


def test_cargo_metadata_rejects_a_package_with_a_non_string_name() -> None:
    found = metadata_of(metadata('{"packages":[{"name":42}]}'))
    assert isinstance(found, Err)
    assert "packages" in found.error.message


@pytest.mark.parametrize(
    "line",
    FrozenList((
        '{"reason":"compiler-artifact","manifest_path":42}',
        '{"reason":"compiler-artifact","package_id":"lib"}',
    )),
)
def test_a_cargo_artifact_requires_a_manifest_path(line: str) -> None:
    found = cargo.cargo_records(line, records=cargo_known(line))
    assert isinstance(found, Err)
    assert "manifest_path" in found.error.message


@pytest.mark.parametrize(
    "text",
    FrozenList(('{"packages":[{"name":"lost"}]}', SOURCELESS)),
)
def test_metadata_without_a_cargo_path_is_malformed(text: str) -> None:
    found = metadata(text)
    assert isinstance(found, Err)
    assert "packages" in found.error.message


@pytest.mark.parametrize(
    ("publish", "publication"),
    FrozenList((
        (None, Publication.PUBLISHABLE),
        ((), Publication.PRIVATE),
        (("crates-io",), Publication.PUBLISHABLE),
    )),
)
def test_a_package_is_publication_unless_its_registries_are_empty(
    publish: OrderedSequence[str] | None,
    *,
    publication: Publication,
) -> None:
    package = package_of(
        PackagePayload(
            name="p",
            manifest_path=PurePosixPath("/p/Cargo.toml"),
            publish=FrozenList(publish) if publish is not None else None,
        ),
    )
    assert package.publication is publication
