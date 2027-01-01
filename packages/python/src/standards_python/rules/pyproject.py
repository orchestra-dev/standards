from enum import Enum, StrEnum, auto
from pathlib import PurePath, PurePosixPath
from typing import Final, Literal, final

from checks.base.modules import ModuleName, within
from checks.base.schema import FrozenJsonValue, Schema
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import field, record
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from std.collections import OrderedSet

type ProjectRole = Literal["runtime"]
type FixtureTool = Literal["UV", "NODE", "RUST", "SCC"]
type Ignores = FrozenOrderedDict[str, FrozenList[str]]


class RuffRules(Enum):
    STABLE = auto()
    PREVIEW = auto()


class LayerCoverage(Enum):
    PARTIAL = auto()
    EXHAUSTIVE = auto()


class UvOrigin(Enum):
    WORKSPACE = auto()
    GIT = auto()


@final
@record
class VultureConfiguration:
    pass


@final
@record
class RuffLint:
    select: FrozenList[str] = field(default_factory=FrozenList)
    ignore: FrozenList[str] = field(default_factory=FrozenList)
    per_file_ignores: Ignores = field(default_factory=FrozenOrderedDict)
    banned_apis: FrozenList[str] = field(default_factory=FrozenList)
    pylint_limits: FrozenOrderedDict[str, int] = field(
        default_factory=FrozenOrderedDict,
    )
    extend_ignore: FrozenList[str] = field(default_factory=FrozenList)
    extend_per_file_ignores: Ignores = field(default_factory=FrozenOrderedDict)
    exclude: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class Ruff:
    lint: RuffLint = field(default_factory=RuffLint)
    exclude: FrozenList[str] = field(default_factory=FrozenList)
    extend_exclude: FrozenList[str] = field(default_factory=FrozenList)
    preview: RuffRules = RuffRules.STABLE


@final
@record
class Basedpyright:
    type_checking_mode: str | None = None
    exclude: FrozenList[str] = field(default_factory=FrozenList)
    ignore: FrozenList[str] = field(default_factory=FrozenList)
    settings: FrozenOrderedDict[str, FrozenJsonValue] = field(
        default_factory=FrozenOrderedDict,
    )


@final
@record
class Mutmut:
    do_not_mutate: FrozenList[str] = field(default_factory=FrozenList)
    only_mutate: FrozenList[str] = field(default_factory=FrozenList)
    do_not_mutate_patterns: FrozenList[str] = field(default_factory=FrozenList)
    pytest_add_cli_args: FrozenList[str] = field(default_factory=FrozenList)


@final
@record
class LayerSettings:
    coverage: LayerCoverage = LayerCoverage.PARTIAL
    layers: FrozenList[str] = field(default_factory=FrozenList)


class IndirectImports(Enum):
    ALLOW = auto()
    FORBID = auto()


class ModuleScope(Enum):
    PACKAGES = auto()
    EXACT_MODULES = auto()


class IgnoreAlert(StrEnum):
    NONE = auto()
    WARN = auto()
    ERROR = auto()


@final
@record
class ImportOptions:
    indirect: IndirectImports = IndirectImports.FORBID
    scope: ModuleScope = ModuleScope.PACKAGES
    alert: IgnoreAlert = IgnoreAlert.ERROR


@final
@record
class ImportContract:
    kind: str | None = None
    containers: FrozenList[ModuleName] = field(default_factory=FrozenList)
    layer_settings: LayerSettings = field(default_factory=LayerSettings)
    name: str = ""
    source_modules: FrozenOrderedSet[ModuleName] = field(
        default_factory=FrozenOrderedSet[ModuleName]
    )
    forbidden_modules: FrozenOrderedSet[ModuleName] = field(
        default_factory=FrozenOrderedSet[ModuleName]
    )
    options: ImportOptions = field(default_factory=ImportOptions)
    modules: FrozenOrderedSet[ModuleName] = field(
        default_factory=FrozenOrderedSet[ModuleName]
    )
    ignore_imports: FrozenOrderedSet[str] = field(
        default_factory=FrozenOrderedSet[str]
    )


@final
@record
class ImportLinter:
    root_package: ModuleName | None = None
    root_packages: FrozenList[ModuleName] = field(default_factory=FrozenList)
    contracts: FrozenList[ImportContract] = field(default_factory=FrozenList)


SHELL_LAYERS: Final = LayerSettings(
    coverage=LayerCoverage.EXHAUSTIVE,
    layers=FrozenList(("(__main__)", "shell", "core")),
)


def shell_containers(project: ImportLinter) -> OrderedSet[ModuleName]:
    roots = (
        (project.root_package,)
        if project.root_package is not None
        else project.root_packages
    )
    profiles = (
        contract
        for contract in project.contracts
        if contract.kind == "layers" and contract.layer_settings == SHELL_LAYERS
    )
    return FrozenOrderedSet(
        container
        for contract in profiles
        for container in contract.containers
        if within(container, roots=roots)
    )


@final
@record
class UvSource:
    name: str
    path: PurePosixPath | None = None
    origins: FrozenOrderedSet[UvOrigin] = field(
        default_factory=FrozenOrderedSet[UvOrigin]
    )


@final
@record
class GitPin:
    name: str
    commit: str
    subdirectory: str = ""


@final
@record
class PythonTools:
    test_tools: FrozenOrderedSet[FixtureTool] = field(
        default_factory=FrozenOrderedSet[FixtureTool]
    )
    interfaces: FrozenList[ModuleName] = field(default_factory=FrozenList)
    pure: FrozenList[ModuleName] = field(default_factory=FrozenList)
    role: ProjectRole | None = None
    record_decorators: FrozenOrderedSet[str] = field(
        default_factory=FrozenOrderedSet[str]
    )
    ruff: Ruff | None = None
    basedpyright: Basedpyright | None = None
    pytest_addopts: FrozenList[str] = field(default_factory=FrozenList)
    mutmut: Mutmut = field(default_factory=Mutmut)
    import_linter: ImportLinter = field(default_factory=ImportLinter)
    vulture: VultureConfiguration | None = None
    uv_sources: FrozenList[UvSource] = field(default_factory=FrozenList)


@final
@record
class Pyproject:
    name: str = ""
    dependencies: FrozenList[str] = field(default_factory=FrozenList)
    dependency_groups: FrozenOrderedDict[str, FrozenList[str]] = field(
        default_factory=FrozenOrderedDict,
    )
    scripts: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict
    )
    entry_points: FrozenOrderedDict[str, FrozenOrderedDict[str, str]] = field(
        default_factory=FrozenOrderedDict,
    )
    tools: PythonTools = field(default_factory=PythonTools)


TEST_SUPPORT: Final = "standards-testkit"
RUNTIME_RULES: Final = FrozenOrderedSet[str]((
    "IMM004",
    "IMM005",
    "IMM006",
    "PLR0904",
    "PUR003",
    "acquire-in-with",
    "class-method-count",
    "effects-are-collaborators",
    "immutable-constructors",
    "immutable-literals",
    "no-dataclass",
    "no-fromkeys",
    "record-field-value-type",
    "records-come-from-std",
    "test-shell-boundary",
    "variadic-tuple",
))
PYPROJECT: Final[Schema[Pyproject]] = Schema(name="Pyproject")


PYPROJECT_FILE: Final = PurePosixPath("pyproject.toml")


def load_pyproject(
    document: Result[Pyproject, Malformed] | None,
    *,
    path: PurePath = PYPROJECT_FILE,
) -> Result[Pyproject, Malformed]:
    match document:
        case None:
            return Ok(Pyproject())
        case Err(error):
            error_at_path = error.at(path.as_posix())
            return Err(error_at_path)
        case _:
            return document


def skipped_rules(role: ProjectRole | None) -> FrozenOrderedSet[str]:
    if role == "runtime":
        return RUNTIME_RULES
    return FrozenOrderedSet()
