from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok
from std.schema import Malformed

from checks.base.package_json import PackageManifest, load_package_json
from checks.runtime.schemas import decode_package


def test_a_missing_manifest_is_empty_and_a_valid_one_is_kept() -> None:
    assert load_package_json(None) == Ok(PackageManifest())
    assert load_package_json(Ok(PackageManifest(name="a"))) == Ok(
        PackageManifest(name="a"),
    )


def test_a_malformed_manifest_is_refused_at_its_path() -> None:
    assert load_package_json(Err(Malformed(message="bad"))) == Err(
        Malformed(message="package.json: bad"),
    )
    assert load_package_json(
        Err(Malformed(message="bad")),
        path="a/package.json",
    ) == Err(Malformed(message="a/package.json: bad"))


def test_a_manifest_reads_workspace_packages_and_its_layer() -> None:
    text = (
        '{"workspaces": {"packages": ["a/*"]}, "standards": {"layer": "core"},'
        ' "devDependencies": {"b": "1"}}'
    )
    assert decode_package(text) == Ok(
        PackageManifest(
            layer="core",
            workspaces=FrozenList(("a/*",)),
            dev_dependencies=FrozenOrderedDict.of({"b": "1"}),
        ),
    )
