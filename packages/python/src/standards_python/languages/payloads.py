from pathlib import PurePosixPath
from typing import Annotated, Final, TypedDict
lazy from collections.abc import Iterator

from checks.base.modules import module_name
from checks.base.schema import EMPTY_MAPPING, FrozenJsonValue
from checks.runtime import schemas
from pydantic import StringConstraints, with_config
from std.codec import as_type, toml
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
lazy from checks.runtime.schemas import Decode
lazy from std.collections import OrderedSequence

from standards_python.rules.dependencies import pinned
from standards_python.rules.pyproject import (
    Basedpyright,
    FixtureTool,
    GitPin,
    IgnoreAlert,
    Ignores,
    ImportContract,
    ImportLinter,
    ImportOptions,
    IndirectImports,
    LayerCoverage,
    LayerSettings,
    ModuleScope,
    Mutmut,
    ProjectRole,
    Pyproject,
    PythonTools,
    Ruff,
    RuffLint,
    RuffRules,
    UvOrigin,
    UvSource,
    VultureConfiguration,
)

TidyImportsTable: Final = TypedDict(
    "TidyImportsTable",
    {"banned-api": FrozenOrderedDict[str, toml.Value]},
    total=False,
)
RuffLintTable: Final = TypedDict(
    "RuffLintTable",
    {
        "select": FrozenList[str],
        "ignore": FrozenList[str],
        "per-file-ignores": FrozenOrderedDict[str, FrozenList[str]],
        "flake8-tidy-imports": TidyImportsTable,
        "pylint": FrozenOrderedDict[str, toml.Value],
        "extend-ignore": FrozenList[str],
        "extend-per-file-ignores": FrozenOrderedDict[str, FrozenList[str]],
        "exclude": FrozenList[str],
    },
    total=False,
)
RuffTable: Final = TypedDict(
    "RuffTable",
    {
        "lint": RuffLintTable,
        "exclude": FrozenList[str],
        "extend-exclude": FrozenList[str],
        "preview": bool,
    },
    total=False,
    extra_items=toml.Value,
)


class BasedpyrightTable(TypedDict, total=False, extra_items=FrozenJsonValue):
    typeCheckingMode: str
    exclude: FrozenList[str]
    ignore: FrozenList[str]


class PytestTable(TypedDict, total=False, extra_items=toml.Value):
    addopts: FrozenList[str]


class MutmutTable(TypedDict, total=False, extra_items=toml.Value):
    do_not_mutate: FrozenList[str]
    only_mutate: FrozenList[str]
    do_not_mutate_patterns: FrozenList[str]
    pytest_add_cli_args: FrozenList[str]


type ImportLinterFlag = (
    bool | Annotated[str, StringConstraints(pattern=r"(?i)^(true|false)$")]
)


class ImportContractTable(TypedDict, total=False, extra_items=toml.Value):
    type: str
    exhaustive: bool
    containers: FrozenList[str]
    layers: FrozenList[str]
    name: str
    source_modules: FrozenList[str]
    forbidden_modules: FrozenList[str]
    allow_indirect_imports: ImportLinterFlag
    as_packages: ImportLinterFlag
    unmatched_ignore_imports_alerting: Annotated[
        str, StringConstraints(pattern=r"^\s*(none|warn|error)?\s*$")
    ]
    modules: FrozenList[str]
    ignore_imports: FrozenList[str]


class ImportLinterTable(TypedDict, total=False, extra_items=toml.Value):
    root_package: str
    root_packages: FrozenList[str]
    contracts: FrozenList[ImportContractTable]


class UvSourceTable(TypedDict, total=False, extra_items=toml.Value):
    path: str
    workspace: bool
    git: str


class UvTable(TypedDict, total=False, extra_items=toml.Value):
    sources: FrozenOrderedDict[str, UvSourceTable | FrozenList[UvSourceTable]]


class StandardsTable(TypedDict, total=False, extra_items=toml.Value):
    interfaces: FrozenList[str]
    test_tools: FrozenList[FixtureTool]
    pure: FrozenList[str]
    role: ProjectRole
    record_decorators: FrozenList[str]


class ToolTables(TypedDict, total=False, extra_items=toml.Value):
    standards: StandardsTable
    ruff: RuffTable
    basedpyright: BasedpyrightTable
    pytest: PytestTable
    mutmut: MutmutTable
    importlinter: ImportLinterTable
    vulture: FrozenOrderedDict[str, toml.Value]
    uv: UvTable


ProjectTable: Final = TypedDict(
    "ProjectTable",
    {
        "name": str,
        "dependencies": FrozenList[str],
        "scripts": FrozenOrderedDict[str, str],
        "entry-points": FrozenOrderedDict[str, FrozenOrderedDict[str, str]],
    },
    total=False,
    extra_items=toml.Value,
)
PyprojectDocument: Final = TypedDict(
    "PyprojectDocument",
    {
        "project": ProjectTable,
        "dependency-groups": FrozenOrderedDict[
            str, FrozenList[str | FrozenOrderedDict[str, str]]
        ],
        "tool": ToolTables,
    },
    total=False,
    extra_items=toml.Value,
)

_: Final = with_config(strict=True)(PyprojectDocument)


class LockSourceTable(TypedDict, total=False, extra_items=toml.Value):
    git: str


class LockPackageTable(TypedDict, total=False, extra_items=toml.Value):
    name: str
    source: LockSourceTable


@with_config(strict=True)
class LockDocument(TypedDict, total=False, extra_items=toml.Value):
    package: FrozenList[LockPackageTable]


def ignores(table: OrderedMapping[str, FrozenList[str]] | None) -> Ignores:
    return FrozenOrderedDict(
        (glob, FrozenList(rules))
        for glob, rules in (table or EMPTY_MAPPING).items()
    )


def ruff_lint(table: RuffLintTable) -> RuffLint:
    tidy = table.get("flake8-tidy-imports", TidyImportsTable())
    return RuffLint(
        select=FrozenList(table.get("select", ())),
        ignore=FrozenList(table.get("ignore", ())),
        per_file_ignores=ignores(table.get("per-file-ignores")),
        banned_apis=FrozenList(tidy.get("banned-api", ())),
        pylint_limits=FrozenOrderedDict(
            (name, value)
            for name, value in table.get("pylint", EMPTY_MAPPING).items()
            if isinstance(value, int)
        ),
        extend_ignore=FrozenList(table.get("extend-ignore", ())),
        extend_per_file_ignores=ignores(table.get("extend-per-file-ignores")),
        exclude=FrozenList(table.get("exclude", ())),
    )


def ruff(table: RuffTable) -> Ruff:
    return Ruff(
        lint=ruff_lint(table.get("lint", RuffLintTable())),
        exclude=FrozenList(table.get("exclude", ())),
        extend_exclude=FrozenList(table.get("extend-exclude", ())),
        preview=RuffRules.PREVIEW if table.get("preview") else RuffRules.STABLE,
    )


def basedpyright(table: BasedpyrightTable) -> Basedpyright:
    return Basedpyright(
        type_checking_mode=table.get("typeCheckingMode"),
        exclude=FrozenList(table.get("exclude", ())),
        ignore=FrozenList(table.get("ignore", ())),
        settings=FrozenOrderedDict.of(table),
    )


def addopts(table: PytestTable) -> FrozenList[str]:
    return FrozenList(table.get("addopts", ()))


def mutmut(table: MutmutTable) -> Mutmut:
    return Mutmut(
        do_not_mutate=FrozenList(table.get("do_not_mutate", ())),
        only_mutate=FrozenList(table.get("only_mutate", ())),
        do_not_mutate_patterns=FrozenList(
            table.get("do_not_mutate_patterns", ()),
        ),
        pytest_add_cli_args=FrozenList(table.get("pytest_add_cli_args", ())),
    )


IGNORE_ALERTS: Final = FrozenOrderedDict.of({
    "none": IgnoreAlert.NONE,
    "warn": IgnoreAlert.WARN,
    "error": IgnoreAlert.ERROR,
})


def enabled(flag: ImportLinterFlag) -> bool:
    match flag:
        case str():
            return flag.lower() == "true"
        case _:
            return flag


def import_contract(table: ImportContractTable) -> ImportContract:
    return ImportContract(
        name=table.get("name", ""),
        source_modules=FrozenOrderedSet(
            map(module_name, table.get("source_modules", ()))
        ),
        forbidden_modules=FrozenOrderedSet(
            map(module_name, table.get("forbidden_modules", ()))
        ),
        options=ImportOptions(
            indirect=IndirectImports.ALLOW
            if enabled(table.get("allow_indirect_imports", False))
            else IndirectImports.FORBID,
            scope=ModuleScope.PACKAGES
            if enabled(table.get("as_packages", True))
            else ModuleScope.EXACT_MODULES,
            alert=IGNORE_ALERTS.get(
                table.get("unmatched_ignore_imports_alerting", "").strip(),
                IgnoreAlert.ERROR,
            ),
        ),
        modules=FrozenOrderedSet(map(module_name, table.get("modules", ()))),
        ignore_imports=FrozenOrderedSet(table.get("ignore_imports", ())),
        kind=table.get("type"),
        containers=FrozenList(map(module_name, table.get("containers", ()))),
        layer_settings=LayerSettings(
            coverage=LayerCoverage.EXHAUSTIVE
            if table.get("exhaustive")
            else LayerCoverage.PARTIAL,
            layers=FrozenList(table.get("layers", ())),
        ),
    )


def import_linter(table: ImportLinterTable) -> ImportLinter:
    return ImportLinter(
        root_package=(
            module_name(root) if (root := table.get("root_package")) else None
        ),
        root_packages=FrozenList(
            map(module_name, table.get("root_packages", ())),
        ),
        contracts=FrozenList(map(import_contract, table.get("contracts", ()))),
    )


def uv_source(name: str, *, table: UvSourceTable) -> UvSource:
    path = table.get("path")
    return UvSource(
        name=name,
        path=PurePosixPath(path) if path else None,
        origins=FrozenOrderedSet(
            origin
            for origin, present in (
                (UvOrigin.WORKSPACE, table.get("workspace")),
                (UvOrigin.GIT, "git" in table),
            )
            if present
        ),
    )


def uv_sources(table: UvTable) -> Iterator[UvSource]:
    return (
        uv_source(name, table=entry)
        for name, declared in table.get("sources", EMPTY_MAPPING).items()
        for entry in ((declared,) if isinstance(declared, dict) else declared)
    )


def python_tools(tables: ToolTables) -> PythonTools:
    found_ruff = tables.get("ruff")
    found_basedpyright = tables.get("basedpyright")
    standards = tables.get("standards", StandardsTable())
    return PythonTools(
        test_tools=standards.get("test_tools", FrozenList[FixtureTool]()),
        interfaces=FrozenList(
            map(module_name, standards.get("interfaces", ())),
        ),
        pure=FrozenList(map(module_name, standards.get("pure", ()))),
        role=standards.get("role"),
        record_decorators=FrozenOrderedSet(
            standards.get("record_decorators", ())
        ),
        ruff=ruff(found_ruff) if found_ruff else None,
        basedpyright=(
            basedpyright(found_basedpyright)
            if found_basedpyright is not None
            else None
        ),
        pytest_addopts=addopts(tables.get("pytest", PytestTable())),
        mutmut=mutmut(tables.get("mutmut", MutmutTable())),
        import_linter=import_linter(
            tables.get("importlinter", ImportLinterTable()),
        ),
        vulture=VultureConfiguration() if "vulture" in tables else None,
        uv_sources=FrozenList(uv_sources(tables.get("uv", UvTable()))),
    )


def pyproject(document: PyprojectDocument) -> Pyproject:
    project = document.get("project", ProjectTable())
    return Pyproject(
        name=project.get("name", ""),
        dependencies=FrozenList(project.get("dependencies", ())),
        dependency_groups=FrozenOrderedDict(
            (
                group,
                FrozenList(
                    entry for entry in entries if isinstance(entry, str)
                ),
            )
            for group, entries in document.get(
                "dependency-groups",
                EMPTY_MAPPING,
            ).items()
        ),
        scripts=FrozenOrderedDict.of(project.get("scripts", EMPTY_MAPPING)),
        entry_points=FrozenOrderedDict(
            (group, FrozenOrderedDict.of(points))
            for group, points in project.get(
                "entry-points",
                EMPTY_MAPPING,
            ).items()
        ),
        tools=python_tools(document.get("tool", ToolTables())),
    )


decode_pyproject: Final[Decode[Pyproject]] = schemas.converted(
    as_type[toml.Text[PyprojectDocument]],
    into=pyproject,
)


def git_source(package: LockPackageTable) -> str:
    source = package.get("source", LockSourceTable())
    return source.get("git", "")


def git_pins(document: LockDocument) -> OrderedSequence[GitPin]:
    return FrozenList(
        found
        for package in document.get("package", ())
        if (
            found := pinned(package.get("name", ""), source=git_source(package))
        )
        is not None
    )


decode_lock: Final[Decode[OrderedSequence[GitPin]]] = schemas.converted(
    as_type[toml.Text[LockDocument]],
    into=git_pins,
)
