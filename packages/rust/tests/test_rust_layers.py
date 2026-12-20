from json import dumps
from typing import Final
lazy from collections.abc import Iterable

from checks.base.values import Outcome
from standards_testkit.fixes import assert_lines_name_the_fix
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
)

from standards_rust.rules.layering import UNLISTED, Layers
from tests.texts import layered, layers_run

CORELESS: Final = (
    "has binaries but no no_std library to hold the pure core; fix: add a"
    " `#![no_std]` library package for the core, or set"
    ' package.metadata.standards.layer = "shell" on this package'
)


def package(
    name: str,
    kinds: Iterable[str],
    layer: object = None,
) -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "name": name,
        "id": f"path+file:///C:/work/{name}#0.1.0",
        "manifest_path": f"C:\\work\\{name}\\Cargo.toml",
        "targets": FrozenList((
            FrozenOrderedDict.of({
                "kind": FrozenList(kinds),
                "src_path": f"C:\\work\\{name}\\src\\lib.rs",
            }),
        )),
        "metadata": FrozenOrderedDict.of({
            "standards": FrozenOrderedDict.of({"layer": layer}),
        })
        if layer is not None
        else None,
    })


def metadata(*packages: OrderedMapping[str, object]) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "workspace_root": "C:\\work",
            "packages": packages,
        }),
        default=dict,
    )


def core_libraries(*packages: OrderedMapping[str, object]) -> Outcome:
    outcome = layers_run(metadata(*packages))
    assert_lines_name_the_fix(outcome.lines if outcome.status else ())
    return outcome


def test_undeclared_libraries_are_core() -> None:
    assert core_libraries(
        package("core", ("lib",)),
        package("io", ("rlib",), layer="shell"),
        package("pure", ("rlib",), layer="core"),
        package("macros", ("proc-macro",)),
        package("app", ("bin",)),
        package("cli", ("lib", "bin"), layer="shell"),
    ) == Outcome(lines=FrozenList(("core", "pure")))


def test_core_libraries_report_invalid_layers() -> None:
    assert core_libraries(
        package("a", ("lib",), layer="Shell"),
        package("b", ("lib",), layer=1),
        package("c", ("lib",), layer=["shell"]),
        package("d", ("lib",)),
    ) == Outcome(
        lines=FrozenList((
            'a/Cargo.toml: package.metadata.standards.layer is "Shell"; fix: set package.metadata.standards.layer to "core" or "shell"',
            'b/Cargo.toml: package.metadata.standards.layer is 1; fix: set package.metadata.standards.layer to "core" or "shell"',
            'c/Cargo.toml: package.metadata.standards.layer is ["shell"]; fix: set package.metadata.standards.layer to "core" or "shell"',
        )),
        status=1,
    )


def test_core_libraries_need_a_library_when_there_are_binaries() -> None:
    assert core_libraries(
        package("app", ("bin",)),
        package("cli", ("bin",), layer="core"),
    ) == Outcome(
        lines=FrozenList((
            f"app/Cargo.toml: {CORELESS}",
            f"cli/Cargo.toml: {CORELESS}",
        )),
        status=1,
    )
    assert core_libraries(
        package("app", ("bin",)),
        package("io", ("lib",), layer="shell"),
    ) == Outcome(lines=FrozenList((f"app/Cargo.toml: {CORELESS}",)), status=1)
    assert core_libraries(package("app", ("bin",), layer="shell")) == Outcome()
    assert (
        core_libraries(package("app", ("lib", "bin"), layer="shell"))
        == Outcome()
    )
    assert core_libraries(
        package("app", ("bin",)),
        package("core", ("lib",)),
    ) == Outcome(lines=FrozenList(("core",)))


def test_layers_name_the_core_libraries() -> None:
    library = package("core", ("lib",), "core")
    found = layered(metadata(library))
    assert found == Layers(libraries=FrozenList(("core",)))
    assert found.problem is None


def test_layers_without_metadata_name_the_failed_listing() -> None:
    assert UNLISTED == "the project has no Cargo.toml"
    assert layered(None) == Layers(problem=UNLISTED)
    assert Layers() == Layers(libraries=FrozenList(), problem=None)


def test_layers_carry_the_problem_of_metadata_they_cannot_read() -> None:
    found = layered("{")
    assert found.libraries == FrozenList()
    assert found.problem is not None
    assert found.problem.startswith("core-libraries: ")
    assert len(found.problem) > len("core-libraries: ")


def test_layers_carry_the_layer_issues() -> None:
    app = package("app", ("bin",))
    found = layered(metadata(app))
    assert found == Layers(problem=f"app/Cargo.toml: {CORELESS}")
    tool = package("tool", ("bin",))
    both = layered(
        metadata(app, tool),
    )
    assert both.problem == "\n".join(
        f"{name}/Cargo.toml: {CORELESS}" for name in ("app", "tool")
    )
