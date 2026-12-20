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
    return ok(load_pyproject(pyproject(text)))


def purity_run(
    text: str | None,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
    trusted: Iterable[str] = (),
) -> Outcome:
    return purity.run(
        loaded(text),
        sources=sources,
        exceptions=exceptions,
        trusted=FrozenList(map(module_name, trusted)),
    )


def dependency_roots(
    text: str | None,
    members: OrderedMapping[str, PurePosixPath],
) -> FrozenList[PurePosixPath]:
    return FrozenList(
        dependencies.dependency_roots(loaded(text), members=members)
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
    return FrozenList(dependencies.path_sources(loaded(text)))


def workspace_names(text: str | None) -> FrozenList[str]:
    return FrozenList(dependencies.workspace_names(loaded(text)))


def use_of(text: str | None, name: str) -> dependencies.Use | None:
    return dependencies.use_of(loaded(text), name=name)


def entry_points(text: str | None) -> FrozenList[tuple[str, str]]:
    return FrozenList(dependencies.entry_points(loaded(text)))


def core_modules(text: str | None) -> FrozenList[str]:
    return FrozenList(map(str, purity.core_modules(loaded(text))))


def trusted_modules(text: str | None) -> FrozenList[str]:
    return FrozenList(map(str, purity.trusted_modules(loaded(text))))


def core_paths(
    text: str | None,
    paths: Iterable[PurePosixPath],
) -> FrozenList[PurePosixPath]:
    return FrozenList(purity.core_paths(loaded(text), paths=paths))


def shell_paths(
    text: str | None,
    paths: Iterable[PurePosixPath],
) -> FrozenList[PurePosixPath]:
    return FrozenList(purity.shell_paths(loaded(text), paths=paths))


def effect_paths(
    text: str | None,
    paths: Iterable[PurePosixPath],
) -> FrozenList[PurePosixPath]:
    return FrozenList(purity.effect_paths(loaded(text), paths=paths))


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
