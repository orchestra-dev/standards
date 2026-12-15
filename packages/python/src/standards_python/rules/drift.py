import ast
from ast import (
    AST,
    Attribute,
    Call,
    Constant,
    Import,
    ImportFrom,
    Load,
    Module,
    Name,
    Store,
    parse,
    walk,
)
from typing import Final
lazy from collections.abc import Iterator

from checks.base.schema import Wanted
from checks.rules.repository.drift import (
    Configuration,
    Snapshot,
    ceilings,
    drift,
    extra,
    hidden_settings,
    intensity,
    missing,
    recorded,
    refusal,
)
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    Membership,
    OrderedMapping,
)
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.base.exceptions import Issue

from standards_python.rules.catalog import PYTHON_RULES
from standards_python.rules.items import parsed_module
from standards_python.rules.pyproject import (
    PYPROJECT,
    Basedpyright,
    LayerCoverage,
    Ruff,
    RuffRules,
    VultureConfiguration,
    load_pyproject,
)
lazy from standards_python.rules.pyproject import ImportLinter, PythonTools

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
    path, key = "pyproject.toml", "tool.ruff.lint"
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
    path, key = "pyproject.toml", "tool.basedpyright"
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


def max_examples(argument: ast.keyword) -> int | None:
    match argument:
        case ast.keyword(
            arg="max_examples",
            value=Constant(value=int(examples)),
        ):
            return examples
        case _:
            return None


def profiles(node: AST) -> Iterator[tuple[str, int]]:
    match node:
        case Call(
            func=Attribute(attr="register_profile"),
            args=[Constant(value=str(name)), *_],
            keywords=keywords,
        ):
            return (
                (name, examples)
                for keyword in keywords
                if (examples := max_examples(keyword)) is not None
            )
        case _:
            return iter(())


def hypothesis_profiles(text: str | None) -> OrderedMapping[str, int]:
    if text is None:
        return FrozenOrderedDict()
    return FrozenOrderedDict(
        profile for node in walk(parse(text)) for profile in profiles(node)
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


def hides(alias: ast.alias, *, read: Membership[str], filename: str) -> bool:
    return alias.asname == alias.name or (
        filename == "__init__.py"
        and alias.asname is not None
        and alias.asname not in read
    )


def hiding_aliases(file: str, *, text: str) -> Iterator[ast.alias]:
    module = parsed(text)
    read = FrozenOrderedSet(
        node.id
        for node in walk(module)
        if isinstance(node, Name) and isinstance(node.ctx, Load)
    )
    _, _, filename = file.rpartition("/")
    return (
        alias
        for node in walk(module)
        if isinstance(node, (Import, ImportFrom))
        for alias in node.names
        if hides(alias, read=read, filename=filename)
    )


CONFIG: Final = "config"
PYTHON_STANDARD: Final = f"{CONFIG}/pyproject.toml"
CONFTEST_STANDARD: Final = f"{CONFIG}/conftest.py"
RULES_CONFIG: Final = f"{CONFIG}/rules/sgconfig.yml"
RULE_FOLDERS: Final = FrozenList((
    f"{CONFIG}/rules/rules",
    f"{CONFIG}/rules-core/rules",
))
RULES_CORE_CONFIG: Final = f"{CONFIG}/rules-core/sgconfig.yml"


def unused_drift(
    snapshot: Snapshot, *, vulture: VultureConfiguration | None
) -> Iterator[Issue]:
    path = "pyproject.toml"
    if vulture is not None:
        yield refusal(
            path,
            problem="tool.vulture would take code out of unused, and vulture never reads it",
            fix="remove tool.vulture, or name the items it kept in an `unused` exception",
        )
    yield from (
        refusal(
            file,
            problem="__all__ would keep its names out of unused",
            fix="remove __all__, or name a library's public items in an `unused` exception",
        )
        for file, text in snapshot.project.items()
        if file.endswith((".py", ".pyw")) and binds_all(text)
    )
    yield from (
        refusal(
            file,
            problem=f"`{alias.name} as {alias.asname}` would keep {alias.name} out of unused",
            fix="import it without `as`, or name a library's public items in an `unused` exception",
        )
        for file, text in snapshot.project.items()
        if file.endswith((".py", ".pyw"))
        for alias in hiding_aliases(file, text=text)
    )


def python_drift(snapshot: Snapshot) -> Result[FrozenList[Issue], Malformed]:
    path = "pyproject.toml"
    standard_path = PYTHON_STANDARD
    standard = load_pyproject(
        recorded(
            snapshot,
            schema=PYPROJECT,
            source=snapshot.standards.get(standard_path),
        ),
        path=standard_path,
    )
    if isinstance(standard, Err):
        return Err(standard.error)
    project = load_pyproject(
        recorded(snapshot, schema=PYPROJECT, source=snapshot.project.get(path)),
    )
    if isinstance(project, Err):
        return Err(project.error)
    return Ok(
        FrozenList(
            pyproject_drift(
                snapshot,
                standard=standard.value.tools,
                project=project.value.tools,
            ),
        ),
    )


def pyproject_drift(
    snapshot: Snapshot,
    *,
    standard: PythonTools,
    project: PythonTools,
) -> Iterator[Issue]:
    path = "pyproject.toml"
    if project.ruff is not None:
        yield from ruff_drift(standard.ruff or Ruff(), project=project.ruff)
    if project.basedpyright is not None and project.basedpyright.settings:
        yield from basedpyright_drift(
            standard.basedpyright or Basedpyright(),
            project=project.basedpyright,
        )
    yield from unused_drift(snapshot, vulture=project.vulture)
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
    conftests = FrozenList(
        file
        for file in map(str, snapshot.files)
        if file.endswith("conftest.py")
    )
    profiles = FrozenOrderedDict(
        (name, value)
        for file in conftests
        for name, value in hypothesis_profiles(
            snapshot.project.get(file),
        ).items()
    )
    yield from intensity(
        next(iter(conftests), "tests/conftest.py"),
        key="hypothesis",
        setting="max_examples",
        standard=hypothesis_profiles(snapshot.standards.get(CONFTEST_STANDARD)),
        project=profiles,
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
    standards=FrozenList((PYTHON_STANDARD, CONFTEST_STANDARD)),
    rules=PYTHON_RULES,
    rule_folders=RULE_FOLDERS,
)
