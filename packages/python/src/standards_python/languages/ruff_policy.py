from ast import Attribute, Call, Import, ImportFrom, Name, walk
from enum import Enum
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Final, final
lazy from ast import Module, expr
lazy from collections.abc import Iterable, Iterator

import std.result
from checks.base import imports
from checks.base.modules import ModuleName, module_name
from checks.languages.judging import readable_texts
from librarian.shell.python_symbols import MissingTypeStubsError
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
)
from std.consumers import grouped
from std.record import amend, record, stateful, to
from std.result import Ok, catching
from std.schema import Malformed
lazy from checks.plan.declaration import Context
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from standards_python.languages.sourced import indexed
from standards_python.rules import (
    codec_inputs,
    ruff_booleans,
    runtime_mechanisms,
    std_api,
    utf8_json,
)
from standards_python.rules.drift import explicit_reexports
from standards_python.rules.policy import python_syntax
from standards_python.rules.source import dotted
from standards_python.rules.vendor_calls import bound_modules, top_of
lazy from standards_python.rules.pyproject import ProjectRole
lazy from standards_python.rules.tool_output import RuffViolation

SERIALIZERS: Final = FrozenOrderedSet("pickle", "_pickle", "cPickle", "shelve")
COPY_MODULES: Final = FrozenOrderedSet("copy", "copyreg")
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
    provided: FrozenOrderedSet[str] = std_api.MISSING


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


def api_name(item: RuffViolation) -> str:
    if item.code != BANNED_API:
        return ""
    name, _, _ = item.message.removeprefix("`").partition("` is banned:")
    return name


def banned_api(item: RuffViolation) -> str:
    return top_of(api_name(item))


def yaml_loader(item: RuffViolation, *, policy: ApiPolicy) -> bool:
    return (
        policy.role != "runtime"
        and std_api.YAML in policy.provided
        and api_name(item) in codec_inputs.YAML_LOADERS
    )


def shell_loader(item: RuffViolation, *, policy: ApiPolicy) -> bool:
    return (
        policy.role != "runtime"
        and item.path in policy.shell
        and api_name(item) == "json.loads"
    )


def retained_api(item: RuffViolation, *, policy: ApiPolicy) -> bool:
    return item.code != BANNED_API or (
        policy.role != "runtime"
        if banned_api(item) in MECHANISMS
        else item.path not in policy.shell or shell_loader(item, policy=policy)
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
    names = FrozenList.of(
        binding
        for node in walk(tree)
        for binding in bound_modules(node, known=FrozenOrderedSet())
    )
    serialization = FrozenOrderedSet.of(
        name for name, module in names if module in SERIALIZERS
    )
    return serialization - FrozenOrderedSet.of(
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
    return FrozenOrderedSet.of(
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
    imports = FrozenList.of(
        pickle_imports(
            node
            for node in walk(source.tree)
            if isinstance(node, Import | ImportFrom)
        )
    )
    banned = FrozenOrderedDict.of_pairs(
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
            FrozenOrderedSet.of(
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
    candidates = FrozenList.of(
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
    allowed = FrozenOrderedSet.of(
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
    lines = text.splitlines()
    source = RuffSource(
        root=root,
        path=path,
        tree=tree,
        lines=FrozenOrderedDict.of_pairs(enumerate(lines, start=1)),
    )
    if loaders := FrozenList.of(
        item for item in findings if shell_loader(item, policy=policy)
    ):
        sites = utf8_json.loader_sites(tree)
        yield from (
            item
            for item in loaders
            if offset(item, lines=source.lines) not in sites
        )
    yield from excluded_security(findings, role=policy.role, source=source)
    yield from excluded_booleans(findings, source=source)
    if policy.role == "runtime":
        mechanisms = FrozenOrderedSet.of(runtime_mechanisms.lint_sites(tree))
        yield from (
            item
            for item in findings
            if (item.code, offset(item, lines=source.lines)) in mechanisms
        )
    if imports.source(path).module in policy.interfaces:
        yield from excluded_reexports(findings, source=source)


def excluded_reexports(
    findings: OrderedSequence[RuffViolation],
    *,
    source: RuffSource,
) -> Iterator[RuffViolation]:
    points = FrozenOrderedSet.of(
        (alias.lineno, alias.col_offset)
        for alias in explicit_reexports(source.tree)
    )
    return (
        item
        for item in findings
        if item.code == REDUNDANT_ALIAS
        and offset(item, lines=source.lines) in points
    )


def runtime_candidate(item: RuffViolation, *, policy: ApiPolicy) -> bool:
    return policy.role == "runtime" and (
        item.code == PICKLE_USE or item.code in runtime_mechanisms.LINT
    )


def candidate(item: RuffViolation, *, policy: ApiPolicy, probe: Probe) -> bool:
    return (
        shell_loader(item, policy=policy)
        or yaml_loader(item, policy=policy)
        or (
            item.code == PICKLE_IMPORT
            and (probe is Probe.ACTIVE or policy.role == "runtime")
        )
        or runtime_candidate(item, policy=policy)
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


@std.result.do
def scoped_findings(
    context: Context,
    found: OrderedSequence[RuffViolation],
    *,
    policy: ApiPolicy,
    probe: Probe,
) -> std.result.Steps[Iterator[RuffViolation], Malformed]:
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

    sources = yield from readable_texts(
        context.project,
        paths=(
            item.path
            for item in found
            if candidate(item, policy=policy, probe=probe)
        ),
    )
    return scoped(sources)


def inspected(item: RuffViolation, *, probe: Probe, policy: ApiPolicy) -> bool:
    return (
        probe is Probe.ACTIVE
        or item.code != BANNED_API
        or shell_loader(item, policy=policy)
        or yaml_loader(item, policy=policy)
    )


def yaml_diagnostics(
    findings: OrderedSequence[RuffViolation],
    *,
    policy: ApiPolicy,
    text: str,
) -> Iterator[RuffViolation]:
    loaders = FrozenList.of(
        item for item in findings if yaml_loader(item, policy=policy)
    )
    if not loaders or not (tree := python_syntax(text)):
        return
    sites = codec_inputs.yaml_sites(tree)
    rows = text.splitlines()
    lines = FrozenOrderedDict.of_pairs(enumerate(rows, start=1))
    yield from (item for item in loaders if offset(item, lines=lines) in sites)


def policy_findings(
    found: OrderedSequence[RuffViolation],
    *,
    policy: ApiPolicy,
    root: Path,
    sources: OrderedMapping[PurePosixPath, str],
    probe: Probe,
) -> Iterator[RuffViolation]:
    files = (
        item for item in found if inspected(item, probe=probe, policy=policy)
    ) ^ grouped(by=finding_path)
    empty = FrozenList[RuffViolation]()
    allowed = FrozenOrderedSet.of(
        item
        for path, text in sources.items()
        for item in excluded_findings(
            files.get(path, empty),
            path=path,
            root=root,
            policy=policy,
            text=text,
        )
    )
    guided = FrozenOrderedSet.of(
        item
        for path, text in sources.items()
        for item in yaml_diagnostics(
            files.get(path, empty), policy=policy, text=text
        )
    )
    for item in found:
        if item in guided:
            yield amend(
                item,
                to(
                    RuffViolation,
                    message=f"{item.message}. {codec_inputs.YAML_GUIDE}",
                ),
            )
        elif retained_api(item, policy=policy) and item not in allowed:
            yield item
