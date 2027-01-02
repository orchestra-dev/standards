lazy from collections.abc import Iterable
lazy from pathlib import PurePath, PurePosixPath

from checks.base.modules import module_name
from standards_testkit.helpers import ok
from std.collections import (
    FrozenList,
    OrderedMapping,
)
from std.result import Result
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.values import Outcome
lazy from std.schema import Malformed

from standards_python.languages.payloads import decode_pyproject
from standards_python.rules import dependencies, purity, tool_config
from standards_python.rules.pyproject import Pyproject, UvSource, load_pyproject


def pyproject(text: str | None) -> Result[Pyproject, Malformed] | None:
    return decode_pyproject(text) if text is not None else None


def loaded(text: str | None) -> Pyproject:
    parsed = pyproject(text)
    return ok(load_pyproject(parsed))


def purity_run(
    text: str | None,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    trusted: Iterable[str] = (),
) -> Outcome:
    modules = FrozenList.of(map(module_name, trusted))
    return purity.run(
        loaded(text),
        sources=sources,
        exceptions=exceptions,
        trusted=modules,
    )


def dependency_roots(
    text: str | None,
    members: OrderedMapping[str, PurePosixPath],
) -> FrozenList[PurePosixPath]:
    project = loaded(text)
    return FrozenList.of(
        dependencies.dependency_roots(project, members=members)
    )


def inherited_sources(
    member: str,
    root: str,
    folder: PurePosixPath,
) -> FrozenList[UvSource]:
    merged = dependencies.inherited(
        loaded(member),
        root=loaded(root),
        folder=folder,
    )
    return merged.tools.uv_sources


def workspace_sourced(text: str | None) -> bool:
    return dependencies.workspace_sourced(loaded(text))


def path_sources(text: str | None) -> FrozenList[tuple[str, PurePosixPath]]:
    project = loaded(text)
    return FrozenList.of(dependencies.path_sources(project))


def workspace_names(text: str | None) -> FrozenList[str]:
    project = loaded(text)
    return FrozenList.of(dependencies.workspace_names(project))


def use_of(text: str | None, name: str) -> dependencies.Use | None:
    return dependencies.use_of(loaded(text), name=name)


def entry_points(text: str | None) -> FrozenList[tuple[str, str]]:
    project = loaded(text)
    return FrozenList.of(dependencies.entry_points(project))


def core_modules(text: str | None) -> FrozenList[str]:
    modules = purity.core_modules(loaded(text))
    return FrozenList.of(map(str, modules))


def trusted_modules(text: str | None) -> FrozenList[str]:
    modules = purity.trusted_modules(loaded(text))
    return FrozenList.of(map(str, modules))


def core_paths(
    text: str | None,
    paths: Iterable[PurePosixPath],
) -> FrozenList[PurePosixPath]:
    project = loaded(text)
    return FrozenList.of(purity.core_paths(project, paths=paths))


def shell_paths(
    text: str | None,
    paths: Iterable[PurePosixPath],
) -> FrozenList[PurePosixPath]:
    project = loaded(text)
    return FrozenList.of(purity.shell_paths(project, paths=paths))


def effect_paths(
    text: str | None,
    paths: Iterable[PurePosixPath],
) -> FrozenList[PurePosixPath]:
    project = loaded(text)
    return FrozenList.of(purity.effect_paths(project, paths=paths))


def basedpyright_config(
    path: PurePath,
    text: str,
    extra_paths: Iterable[PurePath],
) -> Result[str, Malformed]:
    return tool_config.basedpyright_config(
        path,
        pyproject=decode_pyproject(text),
        extra_paths=extra_paths,
    )
