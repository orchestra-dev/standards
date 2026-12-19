from ast import Attribute, Call, Import, ImportFrom, Name, walk
from enum import Enum
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Final, final
lazy from ast import Module, expr
lazy from collections.abc import Iterable, Iterator

from checks.base import imports
from checks.base.modules import ModuleName, module_name
from checks.languages.judging import readable_texts
from librarian.shell.infrastructure.python_sources import MissingTypeStubsError
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    grouped,
)
from std.record import record, stateful
from std.result import Err, Ok, Result, catching
from std.schema import Malformed
lazy from checks.plan.declaration import Context
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from standards_python.languages.sourced import (
    PYPROJECT,
    indexed,
    pyproject_loaded,
)
from standards_python.rules import ruff_booleans
from standards_python.rules.drift import explicit_reexports
from standards_python.rules.policy import python_syntax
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
REDUNDANT_ALIAS: Final = "PLC0414"

type Point = tuple[int, int]


class Probe(Enum):
    ACTIVE = "active"
    UNEXCEPTED = "unexcepted"


@final
@record
class ApiPolicy:
    role: ProjectRole | None
    shell: FrozenOrderedSet[PurePosixPath]
    interfaces: FrozenList[ModuleName] = FrozenList[ModuleName]()


@final
@record
class PickleImport:
    module: ModuleName
    start: Point
    end: Point


@final
@stateful
class RuffSource:
    root: Path
    path: PurePosixPath
    tree: Module
    lines: FrozenOrderedDict[int, str]


def project_role(
    context: Context,
    *,
    part: Pyproject,
) -> Result[ProjectRole | None, Malformed]:
    match context.snapshot:
        case Ok(snapshot) if snapshot.root != context.project:
            root = snapshot.root
        case _:
            return Ok(part.tools.role)
    if part.tools.role is not None:
        return Err(
            Malformed(
                message=f"{context.project}/{PYPROJECT}: declare tool.standards.role in the project root"
            )
        )

    def role(declared: Pyproject) -> ProjectRole | None:
        return declared.tools.role

    return pyproject_loaded(root) >> role


def banned_api(item: RuffViolation) -> str:
    if item.code != BANNED_API:
        return ""
    name, _, _ = item.message.removeprefix("`").partition("` is banned:")
    return top_of(name)


def retained_api(item: RuffViolation, *, policy: ApiPolicy) -> bool:
    return item.code != BANNED_API or (
        policy.role != "runtime"
        if banned_api(item) in MECHANISMS
        else item.path not in policy.shell
    )


def offset(
    item: RuffViolation,
    *,
    lines: OrderedMapping[int, str],
) -> Point | None:
    match item.line, item.column:
        case int() as row, int() as column if (
            column > 0 and (line := lines.get(row)) is not None
        ):
            prefix = "".join(islice(line, column - 1))
            return row, len(prefix.encode())
        case _:
            return None


def pickle_imports(
    tree: Iterable[Import | ImportFrom],
) -> Iterator[PickleImport]:
    return (
        PickleImport(
            module=module_name(module),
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
    imports: Iterable[PickleImport],
    lines: OrderedMapping[int, str],
) -> PickleImport | None:
    point = offset(item, lines=lines)
    return (
        next((node for node in imports if node.start <= point < node.end), None)
        if point is not None
        else None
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


def candidate_references(
    tree: Module,
    *,
    positions: OrderedSet[Point],
) -> Iterator[tuple[Point, expr]]:
    return (
        (point, node.func if isinstance(node, Call) else node)
        for node in walk(tree)
        if isinstance(node, Name | Attribute | Call)
        and (point := (node.lineno, node.col_offset)) in positions
    )


def pickle_references(
    tree: Module,
    *,
    path: PurePosixPath,
    root: Path,
    positions: OrderedSet[Point],
) -> OrderedSet[Point]:
    if not positions:
        return FrozenOrderedSet()
    match catching(MissingTypeStubsError)(indexed)(tree, path, root=root):
        case Ok(resolved):
            pass
        case _:
            return FrozenOrderedSet()
    bindings = serializer_bindings(tree)
    subjects = (
        (point, subject)
        for point, subject in candidate_references(tree, positions=positions)
        if top_of(dotted(subject) or "") in bindings
    )
    return FrozenOrderedSet(
        point
        for point, subject in subjects
        if (symbol := resolved.resolve(subject)) is not None
        and symbol.module in SERIALIZERS
    )


def redundant_import(
    origin: PickleImport,
    *,
    banned: OrderedMapping[Point, str],
    role: ProjectRole | None,
) -> bool:
    return role == "runtime" or banned.get(origin.start) == str(origin.module)


def excluded_security(
    findings: OrderedSequence[RuffViolation],
    *,
    role: ProjectRole | None,
    source: RuffSource,
) -> Iterator[RuffViolation]:
    imports = FrozenList(
        pickle_imports(
            node
            for node in walk(source.tree)
            if isinstance(node, Import | ImportFrom)
        )
    )
    banned = FrozenOrderedDict(
        (point, module)
        for item in findings
        if (module := banned_api(item)) in SERIALIZERS
        and (point := offset(item, lines=source.lines)) is not None
    )
    uses = pickle_references(
        source.tree,
        path=source.path,
        root=source.root,
        positions=(
            FrozenOrderedSet(
                point
                for item in findings
                if item.code == PICKLE_USE
                and (point := offset(item, lines=source.lines)) is not None
            )
            if role == "runtime"
            else FrozenOrderedSet()
        ),
    )
    return (
        item
        for item in findings
        if (
            item.code == PICKLE_USE and offset(item, lines=source.lines) in uses
        )
        or (
            item.code == PICKLE_IMPORT
            and (
                origin := matching_import(
                    item, imports=imports, lines=source.lines
                )
            )
            is not None
            and redundant_import(origin, banned=banned, role=role)
        )
    )


def excluded_booleans(
    findings: OrderedSequence[RuffViolation],
    *,
    source: RuffSource,
) -> Iterator[RuffViolation]:
    candidates = FrozenList(
        (item, code)
        for item in findings
        if (code := item.code) and code in ruff_booleans.CONTEXTUAL
    )
    if not candidates:
        return
    match catching(MissingTypeStubsError)(indexed)(
        source.tree, source.path, root=source.root
    ):
        case Ok(kinds):
            pass
        case _:
            return
    allowed = FrozenOrderedSet(
        ruff_booleans.allowed(
            source.tree, kinds=kinds, file=source.root.absolute() / source.path
        )
    )
    yield from (
        item
        for item, code in candidates
        if (point := offset(item, lines=source.lines)) is not None
        and ruff_booleans.Site(code=code, position=point) in allowed
    )


def excluded_findings(
    findings: OrderedSequence[RuffViolation],
    *,
    path: PurePosixPath,
    root: Path,
    policy: ApiPolicy,
    text: str,
) -> Iterator[RuffViolation]:
    if not (tree := python_syntax(text)):
        return
    source = RuffSource(
        root=root,
        path=path,
        tree=tree,
        lines=FrozenOrderedDict(enumerate(text.splitlines(), start=1)),
    )
    yield from excluded_security(findings, role=policy.role, source=source)
    yield from excluded_booleans(findings, source=source)
    if imports.source(path).module in policy.interfaces:
        yield from excluded_reexports(findings, source=source)


def excluded_reexports(
    findings: OrderedSequence[RuffViolation],
    *,
    source: RuffSource,
) -> Iterator[RuffViolation]:
    points = FrozenOrderedSet(
        (alias.lineno, alias.col_offset)
        for alias in explicit_reexports(source.tree)
    )
    return (
        item
        for item in findings
        if item.code == REDUNDANT_ALIAS
        and offset(item, lines=source.lines) in points
    )


def candidate(item: RuffViolation, *, policy: ApiPolicy, probe: Probe) -> bool:
    return (
        (
            item.code == PICKLE_IMPORT
            and (probe is Probe.ACTIVE or policy.role == "runtime")
        )
        or (policy.role == "runtime" and item.code == PICKLE_USE)
        or (
            item.code == REDUNDANT_ALIAS
            and imports.source(item.path).module in policy.interfaces
        )
        or (
            item.code in ruff_booleans.CONTEXTUAL
            and not item.path.is_absolute()
            and ".." not in item.path.parts
        )
    )


def finding_path(item: RuffViolation) -> PurePosixPath:
    return item.path


def scoped_findings(
    context: Context,
    found: OrderedSequence[RuffViolation],
    *,
    policy: ApiPolicy,
    probe: Probe,
) -> Result[Iterator[RuffViolation], Malformed]:
    def scoped(
        sources: OrderedMapping[PurePosixPath, str],
    ) -> Iterator[RuffViolation]:
        return policy_findings(
            found,
            policy=policy,
            root=context.project,
            sources=sources,
            probe=probe,
        )

    return (
        readable_texts(
            context.project,
            paths=(
                item.path
                for item in found
                if candidate(item, policy=policy, probe=probe)
            ),
        )
        >> scoped
    )


def policy_findings(
    found: OrderedSequence[RuffViolation],
    *,
    policy: ApiPolicy,
    root: Path,
    sources: OrderedMapping[PurePosixPath, str],
    probe: Probe,
) -> Iterator[RuffViolation]:
    files = grouped(
        (
            item
            for item in found
            if probe is Probe.ACTIVE or item.code != BANNED_API
        ),
        by=finding_path,
    )
    allowed = FrozenOrderedSet(
        item
        for path, text in sources.items()
        for item in excluded_findings(
            files.get(path, FrozenList()),
            path=path,
            root=root,
            policy=policy,
            text=text,
        )
    )
    return (
        item
        for item in found
        if retained_api(item, policy=policy) and item not in allowed
    )
