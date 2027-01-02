from pathlib import PurePosixPath
from typing import Final, TypedDict, final
lazy from collections.abc import Iterator

from checks.base.modules import module_name
from checks.base.schema import EMPTY_MAPPING, FrozenJsonValue
from checks.runtime import schemas
from std.codec import Toml, TomlValue
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.schema import Text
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
    {"banned-api": FrozenOrderedDict[str, TomlValue]},
    total=False,
)
RuffLintTable: Final = TypedDict(
    "RuffLintTable",
    {
        "select": FrozenList[str],
        "ignore": FrozenList[str],
        "per-file-ignores": FrozenOrderedDict[str, FrozenList[str]],
        "flake8-tidy-imports": TidyImportsTable,
        "pylint": FrozenOrderedDict[str, TomlValue],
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
    extra_items=TomlValue,
)


class BasedpyrightTable(TypedDict, total=False, extra_items=FrozenJsonValue):
    typeCheckingMode: str
    exclude: FrozenList[str]
    ignore: FrozenList[str]


class PytestTable(TypedDict, total=False, extra_items=TomlValue):
    addopts: FrozenList[str]


class MutmutTable(TypedDict, total=False, extra_items=TomlValue):
    do_not_mutate: FrozenList[str]
    only_mutate: FrozenList[str]
    do_not_mutate_patterns: FrozenList[str]
    pytest_add_cli_args: FrozenList[str]


@final
class SwitchText(Text, pattern="(?i)(true|false)"): ...


@final
class AlertLevel(Text, pattern=r"\s*(none|warn|error)?\s*"): ...


type ImportLinterFlag = bool | SwitchText


class ImportContractTable(TypedDict, total=False, extra_items=TomlValue):
    type: str
    exhaustive: bool
    containers: FrozenList[str]
    layers: FrozenList[str]
    name: str
    source_modules: FrozenList[str]
    forbidden_modules: FrozenList[str]
    allow_indirect_imports: ImportLinterFlag
    as_packages: ImportLinterFlag
    unmatched_ignore_imports_alerting: AlertLevel
    modules: FrozenList[str]
    ignore_imports: FrozenList[str]


class ImportLinterTable(TypedDict, total=False, extra_items=TomlValue):
    root_package: str
    root_packages: FrozenList[str]
    contracts: FrozenList[ImportContractTable]


class UvSourceTable(TypedDict, total=False, extra_items=TomlValue):
    path: str
    workspace: bool
    git: str


class UvTable(TypedDict, total=False, extra_items=TomlValue):
    sources: FrozenOrderedDict[str, UvSourceTable | FrozenList[UvSourceTable]]


class StandardsTable(TypedDict, total=False, extra_items=TomlValue):
    interfaces: FrozenList[str]
    test_tools: FrozenList[FixtureTool]
    pure: FrozenList[str]
    role: ProjectRole
    record_decorators: FrozenList[str]


class ToolTables(TypedDict, total=False, extra_items=TomlValue):
    standards: StandardsTable
    ruff: RuffTable
    basedpyright: BasedpyrightTable
    pytest: PytestTable
    mutmut: MutmutTable
    importlinter: ImportLinterTable
    vulture: FrozenOrderedDict[str, TomlValue]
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
    extra_items=TomlValue,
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
    extra_items=TomlValue,
)


class LockSourceTable(TypedDict, total=False, extra_items=TomlValue):
    git: str


class LockPackageTable(TypedDict, total=False, extra_items=TomlValue):
    name: str
    source: LockSourceTable


class LockDocument(TypedDict, total=False, extra_items=TomlValue):
    package: FrozenList[LockPackageTable]


def ignores(table: OrderedMapping[str, FrozenList[str]] | None) -> Ignores:
    return FrozenOrderedDict.of_pairs(
        (glob, FrozenList.of(rules))
        for glob, rules in (table or EMPTY_MAPPING).items()
    )


def ruff_lint(table: RuffLintTable) -> RuffLint:
    tidy = table.get("flake8-tidy-imports", TidyImportsTable())
    return RuffLint(
        select=FrozenList.of(table.get("select", ())),
        ignore=FrozenList.of(table.get("ignore", ())),
        per_file_ignores=ignores(table.get("per-file-ignores")),
        banned_apis=FrozenList.of(tidy.get("banned-api", ())),
        pylint_limits=FrozenOrderedDict.of_pairs(
            (name, value)
            for name, value in table.get("pylint", EMPTY_MAPPING).items()
            if isinstance(value, int)
        ),
        extend_ignore=FrozenList.of(table.get("extend-ignore", ())),
        extend_per_file_ignores=ignores(table.get("extend-per-file-ignores")),
        exclude=FrozenList.of(table.get("exclude", ())),
    )


def ruff(table: RuffTable) -> Ruff:
    lint = table.get("lint", RuffLintTable())
    return Ruff(
        lint=ruff_lint(lint),
        exclude=FrozenList.of(table.get("exclude", ())),
        extend_exclude=FrozenList.of(table.get("extend-exclude", ())),
        preview=RuffRules.PREVIEW if table.get("preview") else RuffRules.STABLE,
    )


def basedpyright(table: BasedpyrightTable) -> Basedpyright:
    return Basedpyright(
        type_checking_mode=table.get("typeCheckingMode"),
        exclude=FrozenList.of(table.get("exclude", ())),
        ignore=FrozenList.of(table.get("ignore", ())),
        settings=FrozenOrderedDict.of(table),
    )


def addopts(table: PytestTable) -> FrozenList[str]:
    return FrozenList.of(table.get("addopts", ()))


def mutmut(table: MutmutTable) -> Mutmut:
    return Mutmut(
        do_not_mutate=FrozenList.of(table.get("do_not_mutate", ())),
        only_mutate=FrozenList.of(table.get("only_mutate", ())),
        do_not_mutate_patterns=FrozenList.of(
            table.get("do_not_mutate_patterns", ()),
        ),
        pytest_add_cli_args=FrozenList.of(table.get("pytest_add_cli_args", ())),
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
        source_modules=FrozenOrderedSet.of(
            module_name(name) for name in table.get("source_modules", ())
        ),
        forbidden_modules=FrozenOrderedSet.of(
            module_name(name) for name in table.get("forbidden_modules", ())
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
        modules=FrozenOrderedSet.of(
            module_name(name) for name in table.get("modules", ())
        ),
        ignore_imports=FrozenOrderedSet.of(table.get("ignore_imports", ())),
        kind=table.get("type"),
        containers=FrozenList.of(
            module_name(name) for name in table.get("containers", ())
        ),
        layer_settings=LayerSettings(
            coverage=LayerCoverage.EXHAUSTIVE
            if table.get("exhaustive")
            else LayerCoverage.PARTIAL,
            layers=FrozenList.of(table.get("layers", ())),
        ),
    )


def import_linter(table: ImportLinterTable) -> ImportLinter:
    return ImportLinter(
        root_package=(
            module_name(root) if (root := table.get("root_package")) else None
        ),
        root_packages=FrozenList.of(
            (module_name(name) for name in table.get("root_packages", ())),
        ),
        contracts=FrozenList.of(
            import_contract(contract) for contract in table.get("contracts", ())
        ),
    )


def uv_source(name: str, *, table: UvSourceTable) -> UvSource:
    path = table.get("path")
    return UvSource(
        name=name,
        path=PurePosixPath(path) if path else None,
        origins=FrozenOrderedSet.of(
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
    sources = uv_sources(tables.get("uv", UvTable()))
    return PythonTools(
        test_tools=FrozenOrderedSet.of(standards.get("test_tools", ())),
        interfaces=FrozenList.of(
            (module_name(name) for name in standards.get("interfaces", ())),
        ),
        pure=FrozenList.of(
            module_name(name) for name in standards.get("pure", ())
        ),
        role=standards.get("role"),
        record_decorators=FrozenOrderedSet.of(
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
        uv_sources=FrozenList.of(sources),
    )


def pyproject(document: PyprojectDocument) -> Pyproject:
    project = document.get("project", ProjectTable())
    return Pyproject(
        name=project.get("name", ""),
        dependencies=FrozenList.of(project.get("dependencies", ())),
        dependency_groups=FrozenOrderedDict.of_pairs(
            (
                group,
                FrozenList.of(
                    entry for entry in entries if isinstance(entry, str)
                ),
            )
            for group, entries in document.get(
                "dependency-groups",
                EMPTY_MAPPING,
            ).items()
        ),
        scripts=FrozenOrderedDict.of(project.get("scripts", EMPTY_MAPPING)),
        entry_points=FrozenOrderedDict.of_pairs(
            (group, FrozenOrderedDict.of(points))
            for group, points in project.get(
                "entry-points",
                EMPTY_MAPPING,
            ).items()
        ),
        tools=python_tools(document.get("tool", ToolTables())),
    )


decode_pyproject: Final[Decode[Pyproject]] = schemas.converted(
    Toml(PyprojectDocument).parse,
    into=pyproject,
)


def git_source(package: LockPackageTable) -> str:
    source = package.get("source", LockSourceTable())
    return source.get("git", "")


def git_pins(document: LockDocument) -> OrderedSequence[GitPin]:
    return FrozenList.of(
        found
        for package in document.get("package", ())
        if (
            found := pinned(package.get("name", ""), source=git_source(package))
        )
        is not None
    )


decode_lock: Final[Decode[OrderedSequence[GitPin]]] = schemas.converted(
    Toml(LockDocument).parse,
    into=git_pins,
)
