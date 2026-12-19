import ast
from ast import (
    AST,
    Import,
    ImportFrom,
    Load,
    Module,
    Name,
    Store,
    walk,
)
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from checks.base.imports import source
from checks.base.modules import module_name
from checks.base.schema import Wanted
from checks.rules.repository.drift import (
    Configuration,
    Snapshot,
    ceilings,
    drift,
    extra,
    hidden_settings,
    missing,
    recorded,
    refusal,
)
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.result import Ok, do
from std.schema import Malformed
lazy from checks.base.ast_grep import Match
lazy from checks.base.exceptions import Issue
lazy from checks.base.modules import ModuleName
lazy from std.collections import OrderedMapping, OrderedSequence
lazy from std.result import Steps

from standards_python.rules.catalog import PYTHON_RULES
from standards_python.rules.items import parsed_module
from standards_python.rules.pyproject import (
    PYPROJECT,
    Basedpyright,
    ImportContract,
    ImportOptions,
    LayerCoverage,
    Ruff,
    RuffRules,
    VultureConfiguration,
    load_pyproject,
)
lazy from standards_python.rules.pyproject import (
    ImportLinter,
    PythonTools,
)

WEAK: Final = FrozenOrderedSet((
    "off",
    "none",
    "info",
    "information",
    "hint",
    "warn",
    "warning",
    "allow",
))


def ruff_drift(standard: Ruff, *, project: Ruff) -> Iterator[Issue]:
    path, key = PurePosixPath("pyproject.toml"), "tool.ruff.lint"
    standard_lint = standard.lint
    project_lint = project.lint
    yield from missing(
        path,
        key=f"{key}.select",
        standard=standard_lint.select,
        project=project_lint.select,
    )
    yield from extra(
        path,
        key=f"{key}.ignore",
        project=project_lint.ignore,
        standard=standard_lint.ignore,
    )
    for glob, rules in project_lint.per_file_ignores.items():
        yield from extra(
            path,
            key=f"{key}.per-file-ignores.{glob}",
            project=rules,
            standard=standard_lint.per_file_ignores.get(glob, ()),
        )
    yield from missing(
        path,
        key=f"{key}.flake8-tidy-imports.banned-api",
        standard=standard_lint.banned_apis,
        project=project_lint.banned_apis,
    )
    yield from ceilings(
        path,
        prefix=f"{key}.pylint",
        standard=standard_lint.pylint_limits,
        project=project_lint.pylint_limits,
    )
    yield from hidden_settings(
        path,
        prefix=key,
        settings=(
            ("extend-ignore", project_lint.extend_ignore),
            ("extend-per-file-ignores", project_lint.extend_per_file_ignores),
            ("exclude", project_lint.exclude),
        ),
    )
    yield from hidden_settings(
        path,
        prefix="tool.ruff",
        settings=(
            ("exclude", project.exclude),
            ("extend-exclude", project.extend_exclude),
        ),
    )
    if (
        standard.preview is RuffRules.PREVIEW
        and project.preview is RuffRules.STABLE
    ):
        yield drift(
            path,
            key="tool.ruff.preview",
            problem="tool.ruff.preview is off",
            fix="set it to true",
        )


def basedpyright_drift(
    standard: Basedpyright,
    *,
    project: Basedpyright,
) -> Iterator[Issue]:
    path, key = PurePosixPath("pyproject.toml"), "tool.basedpyright"
    mode = "typeCheckingMode"
    if project.type_checking_mode != standard.type_checking_mode:
        wanted = standard.type_checking_mode
        yield drift(
            path,
            key=f"{key}.{mode}",
            problem=f"{key}.{mode} is not `{wanted}`",
            fix=f"set it to `{wanted}`",
        )
    yield from (
        drift(
            path,
            key=f"{key}.{name}",
            problem=f"{key}.{name} weakens a check",
            fix=f"remove {key}.{name}",
        )
        for name, value in project.settings.items()
        if name not in standard.settings
        and (value is False or (isinstance(value, str) and value in WEAK))
    )
    yield from hidden_settings(
        path,
        prefix=key,
        settings=(("exclude", project.exclude), ("ignore", project.ignore)),
    )


def layered(data: ImportLinter) -> bool:
    return any(
        contract.kind == "layers"
        and contract.layer_settings.coverage is LayerCoverage.EXHAUSTIVE
        for contract in data.contracts
    )


def parsed(text: str) -> Module:
    match parsed_module(text):
        case Ok(tree):
            return tree
        case _:
            return Module()


def binds_all(text: str) -> bool:
    return any(
        isinstance(node, Name)
        and node.id == "__all__"
        and isinstance(node.ctx, Store)
        for node in walk(parsed(text))
    )


def hides(alias: ast.alias, *, read: OrderedSet[str], filename: str) -> bool:
    return alias.asname == alias.name or (
        filename == "__init__.py"
        and alias.asname is not None
        and alias.asname not in read
    )


def explicit_reexports(module: Module) -> Iterator[ast.alias]:
    return (
        alias
        for alias in aliases(module.body)
        if alias.asname == alias.name and not alias.name.startswith("_")
    )


def aliases(nodes: Iterable[AST]) -> Iterator[ast.alias]:
    return (
        alias
        for node in nodes
        if isinstance(node, (Import, ImportFrom))
        for alias in node.names
    )


def import_matches(
    matches: Iterable[Match],
    *,
    sources: OrderedMapping[PurePosixPath, str],
    interfaces: OrderedSequence[ModuleName],
) -> Iterator[Match]:
    exported = FrozenOrderedSet(
        (path, alias.lineno, alias.col_offset)
        for path, text in sources.items()
        if source(path).module in interfaces
        for alias in explicit_reexports(parsed(text))
    )
    return (
        match
        for match in matches
        if match.rule != "imports-keep-their-names"
        or (match.path, match.line, match.column) not in exported
    )


class ModuleVisibility(Enum):
    INTERFACE = auto()
    INTERNAL = auto()


def hiding_aliases(
    file: str,
    *,
    text: str,
    visibility: ModuleVisibility,
) -> Iterator[ast.alias]:
    module = parsed(text)
    exported = FrozenOrderedSet(
        explicit_reexports(module)
        if visibility is ModuleVisibility.INTERFACE
        else ()
    )
    read = FrozenOrderedSet(
        node.id
        for node in walk(module)
        if isinstance(node, Name) and isinstance(node.ctx, Load)
    )
    _, _, filename = file.rpartition("/")
    return (
        alias
        for alias in aliases(walk(module))
        if alias not in exported and hides(alias, read=read, filename=filename)
    )


CONFIG: Final = "config"
PYTHON_STANDARD: Final = f"{CONFIG}/pyproject.toml"
RULES_CONFIG: Final = f"{CONFIG}/rules/sgconfig.yml"
RULE_FOLDERS: Final = FrozenList((
    f"{CONFIG}/rules/rules",
    f"{CONFIG}/rules-core/rules",
))
RULES_CORE_CONFIG: Final = f"{CONFIG}/rules-core/sgconfig.yml"


def unused_drift(
    snapshot: Snapshot,
    *,
    vulture: VultureConfiguration | None,
    interfaces: OrderedSet[ModuleName],
) -> Iterator[Issue]:
    path = PurePosixPath("pyproject.toml")
    if vulture is not None:
        yield refusal(
            path,
            problem="tool.vulture would take code out of unused, and vulture never reads it",
            fix="remove tool.vulture, or name the items it kept in an `unused` exception",
        )
    yield from (
        refusal(
            PurePosixPath(file),
            problem="__all__ would keep its names out of unused",
            fix="remove __all__, or name a library's public items in an `unused` exception",
        )
        for file, text in snapshot.project.items()
        if file.endswith((".py", ".pyw")) and binds_all(text)
    )
    yield from (
        refusal(
            PurePosixPath(file),
            problem=f"`{alias.name} as {alias.asname}` would keep {alias.name} out of unused",
            fix="import it without `as`, or name a library's public items in an `unused` exception",
        )
        for file, text in snapshot.project.items()
        if file.endswith((".py", ".pyw"))
        for alias in hiding_aliases(
            file,
            text=text,
            visibility=ModuleVisibility.INTERFACE
            if source(PurePosixPath(file)).module in interfaces
            else ModuleVisibility.INTERNAL,
        )
    )


@do
def python_drift(snapshot: Snapshot) -> Steps[FrozenList[Issue], Malformed]:
    path = "pyproject.toml"
    standard_path = PYTHON_STANDARD
    standard = yield from load_pyproject(
        recorded(
            snapshot,
            schema=PYPROJECT,
            source=snapshot.standards.get(standard_path),
        ),
        path=PurePosixPath(standard_path),
    )
    project = yield from load_pyproject(
        recorded(snapshot, schema=PYPROJECT, source=snapshot.project.get(path)),
    )
    return FrozenList(
        pyproject_drift(
            snapshot, standard=standard.tools, project=project.tools
        ),
    )


def pyproject_drift(
    snapshot: Snapshot,
    *,
    standard: PythonTools,
    project: PythonTools,
) -> Iterator[Issue]:
    path = PurePosixPath("pyproject.toml")
    if project.ruff is not None:
        yield from ruff_drift(standard.ruff or Ruff(), project=project.ruff)
    if project.basedpyright is not None and project.basedpyright.settings:
        yield from basedpyright_drift(
            standard.basedpyright or Basedpyright(),
            project=project.basedpyright,
        )
    yield from unused_drift(
        snapshot,
        vulture=project.vulture,
        interfaces=FrozenOrderedSet(project.interfaces),
    )
    yield from missing(
        path,
        key="tool.pytest.addopts",
        standard=standard.pytest_addopts,
        project=project.pytest_addopts,
    )
    mutmut = project.mutmut
    yield from hidden_settings(
        path,
        prefix="tool.mutmut",
        settings=(
            ("do_not_mutate", mutmut.do_not_mutate),
            ("only_mutate", mutmut.only_mutate),
            ("do_not_mutate_patterns", mutmut.do_not_mutate_patterns),
        ),
    )
    yield from missing(
        path,
        key="tool.mutmut.pytest_add_cli_args",
        standard=standard.mutmut.pytest_add_cli_args,
        project=mutmut.pytest_add_cli_args,
    )
    if layered(standard.import_linter) and not layered(project.import_linter):
        yield drift(
            path,
            key="tool.importlinter.layers",
            problem="tool.importlinter lacks an exhaustive layers contract",
            fix="add a `layers` contract with `exhaustive = true`",
        )

    yield from shell_contract_drift(
        path, standard=standard.import_linter, project=project.import_linter
    )


def packaged_contract(
    contract: ImportContract,
    *,
    standard: str,
    project: str,
) -> ImportContract:
    def with_root(module: str) -> str:
        return (
            project + module.removeprefix(standard)
            if module.startswith(f"{standard}.")
            else module
        )

    def with_module_root(module: ModuleName) -> ModuleName:
        return module_name(with_root(str(module)))

    def with_arrow(imports: str) -> str:
        return " -> ".join(map(with_root, imports.split(" -> ")))

    return ImportContract(
        kind=contract.kind,
        containers=contract.containers,
        layer_settings=contract.layer_settings,
        name=contract.name,
        options=ImportOptions(
            indirect=contract.options.indirect,
            scope=contract.options.scope,
            alert=contract.options.alert,
        ),
        source_modules=FrozenOrderedSet(
            map(with_module_root, contract.source_modules)
        ),
        forbidden_modules=FrozenOrderedSet(
            map(with_module_root, contract.forbidden_modules)
        ),
        modules=FrozenOrderedSet(map(with_module_root, contract.modules)),
        ignore_imports=FrozenOrderedSet(
            map(with_arrow, contract.ignore_imports)
        ),
    )


def uses_shell_profile(
    standard: ImportLinter,
    *,
    project: ImportLinter,
) -> bool:
    return any(
        expected.kind == "layers"
        and bool(expected.layer_settings.layers)
        and expected.layer_settings == actual.layer_settings
        and actual.kind == "layers"
        for expected in standard.contracts
        for actual in project.contracts
    )


def shell_contract_drift(
    path: PurePosixPath,
    *,
    standard: ImportLinter,
    project: ImportLinter,
) -> Iterator[Issue]:
    if standard.root_package is None:
        return
    if project.root_package is None:
        return
    if not uses_shell_profile(standard, project=project):
        return
    yield from (
        drift(
            path,
            key=f"tool.importlinter.contracts:{contract.name}",
            problem=f"shell contract `{contract.name}` differs from the standard",
            fix=f"copy the standard contract for {project.root_package}",
        )
        for contract in standard.contracts
        if contract.kind in {"forbidden", "independence"}
        and packaged_contract(
            contract,
            standard=str(standard.root_package),
            project=str(project.root_package),
        )
        not in project.contracts
    )


def python_wanted(snapshot: Snapshot) -> Iterator[Wanted]:
    return (
        Wanted(schema=PYPROJECT, text=source)
        for source in (
            snapshot.standards.get(PYTHON_STANDARD),
            snapshot.project.get("pyproject.toml"),
        )
        if source is not None
    )


PYTHON: Final = Configuration(
    extensions=FrozenList((".py", ".pyw")),
    project=FrozenList(("pyproject.toml",)),
    standards=FrozenList((PYTHON_STANDARD,)),
    rules=PYTHON_RULES,
    rule_folders=RULE_FOLDERS,
)
