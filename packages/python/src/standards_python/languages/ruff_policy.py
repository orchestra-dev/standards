from ast import Attribute, Call, Import, ImportFrom, Name, parse, walk
from pathlib import Path, PurePosixPath
from typing import Final, final
lazy from ast import Module
lazy from collections.abc import Mapping, Sequence

from checks.languages.judging import texts
from librarian.shell.infrastructure.python_sources import MissingTypeStubsError
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    grouped,
)
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed
lazy from checks.plan.declaration import Context

from standards_python.languages.sourced import (
    PYPROJECT,
    indexed,
    pyproject_loaded,
)
from standards_python.rules.source import dotted
from standards_python.rules.vendor_calls import bound_modules, top_of
lazy from standards_python.rules.pyproject import ProjectRole, Pyproject
lazy from standards_python.rules.tool_output import RuffViolation

SERIALIZERS: Final = FrozenOrderedSet((
    "pickle",
    "_pickle",
    "cPickle",
    "shelve",
))
COPY_MODULES: Final = FrozenOrderedSet(("copy", "copyreg"))
MECHANISMS: Final = SERIALIZERS | COPY_MODULES
BANNED_API: Final = "TID251"
PICKLE_USE: Final = "S301"
PICKLE_IMPORT: Final = "S403"

type Point = tuple[int, int]


@final
@record
class ApiPolicy:
    role: ProjectRole | None
    shell: FrozenOrderedSet[PurePosixPath]


@final
@record
class PickleImport:
    module: str
    start: Point
    end: Point


def project_role(
    context: Context, *, part: Pyproject
) -> Result[ProjectRole | None, Malformed]:
    snapshot = context.snapshot
    if not isinstance(snapshot, Ok) or snapshot.value.root == context.project:
        return Ok(part.tools.role)
    if part.tools.role is not None:
        return Err(
            Malformed(
                message=f"{context.project}/{PYPROJECT}: declare tool.standards.role in the project root"
            )
        )
    loaded = pyproject_loaded(snapshot.value.root)
    return (
        Err(loaded.error)
        if isinstance(loaded, Err)
        else Ok(loaded.value.tools.role)
    )


def banned_api(item: RuffViolation) -> str:
    if item.code != BANNED_API:
        return ""
    name, _, _ = item.message.removeprefix("`").partition("` is banned:")
    return name.partition(".")[0]


def retained_api(item: RuffViolation, *, policy: ApiPolicy) -> bool:
    if item.code != BANNED_API:
        return True
    if banned_api(item) in MECHANISMS:
        return policy.role != "runtime"
    return item.path not in policy.shell


def offset(item: RuffViolation, *, lines: Sequence[str]) -> Point | None:
    row, column = item.line, item.column
    if row is None or column is None or column < 1 or not 0 < row <= len(lines):
        return None
    return row, len(lines[row - 1][: column - 1].encode())


def pickle_imports(
    tree: FrozenList[Import | ImportFrom],
) -> FrozenList[PickleImport]:
    return FrozenList(
        PickleImport(
            module=module,
            start=(node.lineno, node.col_offset),
            end=(node.end_lineno or node.lineno, node.end_col_offset or 0),
        )
        for statement in tree
        for node, module in (
            ((alias, alias.name) for alias in statement.names)
            if isinstance(statement, Import)
            else ((statement, statement.module or ""),)
        )
        if module in SERIALIZERS
        and (isinstance(statement, Import) or statement.level == 0)
    )


def matching_import(
    item: RuffViolation,
    *,
    imports: Sequence[PickleImport],
    lines: Sequence[str],
) -> PickleImport | None:
    point = offset(item, lines=lines)
    if point is None:
        return None
    return next(
        (node for node in imports if node.start <= point < node.end), None
    )


def serializer_bindings(tree: Module) -> FrozenOrderedSet[str]:
    names = FrozenList(
        binding
        for node in walk(tree)
        for binding in bound_modules(node, known=FrozenOrderedSet())
    )
    serialization = FrozenOrderedSet(
        name for name, module in names if module in SERIALIZERS
    )
    return serialization - FrozenOrderedSet(
        name for name, module in names if module not in SERIALIZERS
    )


def pickle_references(
    tree: Module,
    *,
    path: PurePosixPath,
    root: Path,
    positions: FrozenOrderedSet[Point],
) -> FrozenOrderedSet[Point]:
    if not positions:
        return FrozenOrderedSet()
    try:
        resolved = indexed(tree, path.as_posix(), root=root)
    except MissingTypeStubsError:
        return FrozenOrderedSet()
    bindings = serializer_bindings(tree)
    return FrozenOrderedSet(
        point
        for node in walk(tree)
        if isinstance(node, Name | Attribute | Call)
        and (point := (node.lineno, node.col_offset)) in positions
        for subject in (node.func if isinstance(node, Call) else node,)
        if top_of(dotted(subject) or "") in bindings
        and (symbol := resolved.resolve(subject)) is not None
        and symbol.module in SERIALIZERS
    )


def redundant_import(
    origin: PickleImport,
    *,
    banned: Mapping[Point, str],
    role: ProjectRole | None,
) -> bool:
    return role == "runtime" or banned.get(origin.start) == origin.module


def excluded_security(
    findings: Sequence[RuffViolation],
    *,
    path: PurePosixPath,
    root: Path,
    role: ProjectRole | None,
    text: str,
) -> FrozenOrderedSet[RuffViolation]:
    try:
        tree = parse(text, filename=path.as_posix())
    except SyntaxError:
        return FrozenOrderedSet()
    imports = pickle_imports(
        FrozenList(
            node for node in walk(tree) if isinstance(node, Import | ImportFrom)
        )
    )
    lines = FrozenList(text.splitlines())
    banned = FrozenOrderedDict(
        (point, module)
        for item in findings
        if (module := banned_api(item)) in SERIALIZERS
        and (point := offset(item, lines=lines)) is not None
    )
    uses = pickle_references(
        tree,
        path=path,
        root=root,
        positions=FrozenOrderedSet(
            point
            for item in findings
            if role == "runtime"
            and item.code == PICKLE_USE
            and (point := offset(item, lines=lines)) is not None
        ),
    )
    return FrozenOrderedSet(
        item
        for item in findings
        if (item.code == PICKLE_USE and offset(item, lines=lines) in uses)
        or (
            item.code == PICKLE_IMPORT
            and (origin := matching_import(item, imports=imports, lines=lines))
            is not None
            and redundant_import(origin, banned=banned, role=role)
        )
    )


def candidate(
    item: RuffViolation, *, role: ProjectRole | None, deduplicate: bool
) -> bool:
    return (
        item.code == PICKLE_IMPORT and (deduplicate or role == "runtime")
    ) or (role == "runtime" and item.code == PICKLE_USE)


def finding_path(item: RuffViolation) -> PurePosixPath:
    return item.path


def scoped_findings(
    context: Context,
    found: Sequence[RuffViolation],
    *,
    policy: ApiPolicy,
    deduplicate: bool,
) -> FrozenList[RuffViolation]:
    return policy_findings(
        found,
        policy=policy,
        root=Path(context.project),
        sources=texts(
            context.project,
            paths=(
                item.path
                for item in found
                if candidate(item, role=policy.role, deduplicate=deduplicate)
            ),
        ),
        deduplicate=deduplicate,
    )


def policy_findings(
    found: Sequence[RuffViolation],
    *,
    policy: ApiPolicy,
    root: Path,
    sources: Mapping[PurePosixPath, str],
    deduplicate: bool,
) -> FrozenList[RuffViolation]:
    files = grouped(
        (item for item in found if deduplicate or item.code != BANNED_API),
        by=finding_path,
    )
    allowed = FrozenOrderedSet(
        item
        for path, text in sources.items()
        for item in excluded_security(
            files.get(path, FrozenList()),
            path=path,
            root=root,
            role=policy.role,
            text=text,
        )
    )
    return FrozenList(
        item
        for item in found
        if retained_api(item, policy=policy) and item not in allowed
    )
