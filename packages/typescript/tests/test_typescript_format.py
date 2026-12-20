from json import dumps
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base.git_index import File
from checks.base.package_json import PackageManifest
from standards_testkit.helpers import manifests
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Ok, Result
from std.schema import Malformed

from standards_typescript.rules.format_scopes import (
    member_manifests,
    owner,
    pattern_supported,
    scopes,
    workspace_format,
)

MEMBERS: Final = ("packages/a/package.json", "packages/b/package.json")
PATHS: Final = (
    "package.json",
    *MEMBERS,
    "apps/x/package.json",
    "packages/a/src/package.json.ts",
    "packages/c/notpackage.json",
    "README.md",
)


def tracked(
    *paths: PurePosixPath,
    mode: str = "100644",
) -> OrderedSequence[File]:
    return FrozenList(File(path=path, blob=f"{mode} sha") for path in paths)


FILES: Final = tracked(*map(PurePosixPath, PATHS))


def workspaces(
    declared: Iterable[str],
) -> Result[PackageManifest, Malformed]:
    return Ok(PackageManifest(workspaces=FrozenList(declared)))


@pytest.mark.parametrize(
    "declared",
    FrozenList((
        FrozenList(("./packages/*/", "tools")),
        FrozenList(("packages/a", "packages/b")),
        FrozenList(("packages/*",)),
    )),
)
def test_the_members_are_the_manifests_the_workspaces_match(
    declared: Iterable[str],
) -> None:
    assert member_manifests(FILES, manifest=workspaces(declared)) == FrozenList(
        map(PurePosixPath, MEMBERS)
    )


@pytest.mark.parametrize(
    "files",
    FrozenList((
        FILES[1:],
        FrozenList((
            *FILES,
            *tracked(PurePosixPath("packages/a/link"), mode="120000"),
        )),
        FrozenList((*FILES, *tracked(PurePosixPath(".oxfmtrc.json")))),
        FrozenList((*FILES, *tracked(PurePosixPath(".oxfmtrc.jsonc")))),
        FrozenList((*FILES, *tracked(PurePosixPath("src/[id].ts")))),
        FrozenList((*FILES, *tracked(PurePosixPath("src/a?.ts")))),
        FrozenList((*FILES, *tracked(PurePosixPath("-rf.ts")))),
        FrozenList((*FILES, *tracked(PurePosixPath("!a.ts")))),
        FrozenList((*FILES, *tracked(PurePosixPath("src\\a.ts")))),
    )),
)
def test_files_formatting_cannot_name_safely_leave_no_members(
    files: OrderedSequence[File],
) -> None:
    assert member_manifests(files, manifest=workspaces(["packages/*"])) == ()


def test_an_executable_file_keeps_the_members() -> None:
    files = FrozenList((
        *FILES,
        *tracked(PurePosixPath("bin/run.ts"), mode="100755"),
    ))
    assert member_manifests(
        files, manifest=workspaces(["packages/*"])
    ) == FrozenList(map(PurePosixPath, MEMBERS))


@pytest.mark.parametrize(
    "manifest",
    FrozenList((
        None,
        Err(Malformed(message="bad")),
        Ok(PackageManifest()),
        workspaces(FrozenList()),
        workspaces(FrozenList(("packages/**",))),
        workspaces(FrozenList(("packages/*", "packages/a*"))),
        workspaces(FrozenList(("packages/*", "../shared"))),
        workspaces(FrozenList(("packages/*", "packages/./a"))),
        workspaces(FrozenList(("packages/*", "packages/{a,b}"))),
    )),
)
def test_workspaces_formatting_cannot_follow_leave_no_members(
    manifest: Result[PackageManifest, Malformed] | None,
) -> None:
    assert member_manifests(FILES, manifest=manifest) == ()


@pytest.mark.parametrize(
    "pattern",
    FrozenList(("packages/*", "@scope/a-b_c.d", "*", "packages/a")),
)
def test_a_pattern_of_literal_or_wildcard_parts_is_supported(
    pattern: str,
) -> None:
    assert pattern_supported(pattern)


@pytest.mark.parametrize(
    "pattern",
    FrozenList((
        "packages/.",
        "../packages",
        "packages/a*",
        "packages/**",
        "packages//a",
    )),
)
def test_a_pattern_with_any_other_part_is_unsupported(pattern: str) -> None:
    assert not pattern_supported(pattern)


NAMED: Final = FrozenOrderedDict.of({
    "package.json": dumps(
        FrozenOrderedDict.of({"workspaces": FrozenList(("packages/*",))}),
        default=dict,
    ),
    "packages/a/package.json": '{"name": "a"}',
    "packages/b/package.json": '{"name": "b"}',
})


def test_each_uniquely_named_member_is_a_format_scope() -> None:
    assert scopes(FILES, manifests=manifests(NAMED)) == (
        "packages/a",
        "packages/b",
    )


@pytest.mark.parametrize(
    "member",
    FrozenList(("{}", '{"name": ""}', '{"name": "a"}', "[")),
)
def test_members_without_unique_names_leave_no_scopes(member: str) -> None:
    texts = FrozenOrderedDict.of({**NAMED, "packages/b/package.json": member})
    assert scopes(FILES, manifests=manifests(texts)) == ()


def test_a_member_missing_its_manifest_leaves_no_scopes() -> None:
    texts = FrozenOrderedDict.of({
        key: value for key, value in NAMED.items() if "/b/" not in key
    })
    assert scopes(FILES, manifests=manifests(texts)) == ()


@pytest.mark.parametrize("member", FrozenList((".config", "node_modules")))
def test_a_hidden_or_installed_member_leaves_no_scopes(member: str) -> None:
    path = f"{member}/package.json"
    texts: OrderedMapping[str, str] = FrozenOrderedDict.of({
        "package.json": dumps(
            FrozenOrderedDict.of({"workspaces": FrozenList(("*",))}),
            default=dict,
        ),
        path: '{"name": "hidden"}',
    })
    files = tracked(PurePosixPath("package.json"), PurePosixPath(path))
    assert (
        scopes(
            files,
            manifests=manifests(texts),
        )
        == ()
    )


def test_a_path_is_owned_by_its_deepest_scope() -> None:
    found = ("packages", "packages/a", "packages/ab")
    assert (
        owner(PurePosixPath("packages/a/src/x.ts"), scopes=found)
        == "packages/a"
    )
    assert (
        owner(PurePosixPath("packages/ab/x.ts"), scopes=found) == "packages/ab"
    )
    assert owner(PurePosixPath("packages/x.ts"), scopes=found) == "packages"
    assert owner(PurePosixPath("packages"), scopes=found) == "."
    assert owner(PurePosixPath("apps/x.ts"), scopes=found) == "."


WORKSPACE: Final = FrozenOrderedDict.of({
    "package.json": dumps(
        FrozenOrderedDict.of({"workspaces": FrozenList(("packages/*",))}),
        default=dict,
    ),
    "packages/a/package.json": '{"name":"a"}',
    "packages/b/package.json": '{"name":"b"}',
})


def test_workspace_format_scopes_the_root_and_each_member() -> None:
    common = tracked(*map(PurePosixPath, WORKSPACE))
    root = tracked(PurePosixPath("tools/build.ts"))
    member = tracked(PurePosixPath("packages/a/src/x.ts"))
    formatting = workspace_format(
        FrozenList((*common, *root, *member)),
        manifests=manifests(WORKSPACE),
    )
    assert formatting.owners == FrozenOrderedDict.of({
        PurePosixPath("tools/build.ts"): ".",
        PurePosixPath("packages/a/src/x.ts"): "packages/a",
    })
    assert formatting.scopes == (".", "packages/a", "packages/b")


def test_workspace_format_leaves_out_a_project_scope_without_scripts() -> None:
    common = tracked(*map(PurePosixPath, WORKSPACE))
    member = tracked(PurePosixPath("packages/a/src/x.ts"))
    formatting = workspace_format(
        FrozenList((*common, *member)),
        manifests=manifests(WORKSPACE),
    )
    assert formatting.scopes == ("packages/a", "packages/b")
