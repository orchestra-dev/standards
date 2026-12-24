from enum import StrEnum, auto
from json import dumps
from pathlib import PurePath, PurePosixPath
from typing import Final, final
lazy from collections.abc import Iterable, Iterator

import std.result
from checks.base.schema import FrozenJsonValue
from checks.base.values import Outcome, absolute, listing, normalized
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSet,
)
from std.record import record
from std.result import Err, Ok, Result
from std.schema import Malformed

COMPILER: Final = "tsconfig.json"
TSGOLINT: Final = "checks-tsgolint"


@final
@record
class Merged:
    extends: tuple[str, str]
    document: FrozenOrderedDict[str, FrozenJsonValue]


@final
@record
class FileRules:
    files: FrozenList[PurePosixPath]
    document: FrozenOrderedDict[str, FrozenJsonValue]


@final
@record
class Headless:
    configs: FrozenList[FileRules]
    source_overrides: FrozenOrderedDict[str, str]
    document: FrozenOrderedDict[str, FrozenJsonValue]


def merged(
    project_config: str,
    *,
    standard_config: str,
    type_roots: str,
) -> str:
    return encoded(
        FrozenOrderedDict.of({
            "extends": (project_config, standard_config),
            "compilerOptions": FrozenOrderedDict.of({
                "typeRoots": (type_roots,)
            }),
        }),
    )


def encoded[V](document: OrderedMapping[str, V]) -> str:
    return dumps(document, default=dict)


@final
@record
class Overlay:
    merged_path: PurePosixPath
    merged: Result[Merged, Malformed]
    original: str
    included: str
    resolved: Result[FrozenList[PurePosixPath], Malformed]
    cwd: PurePath


@final
@record
class Launch:
    binary: str
    merged: str
    included: str
    resolved: str


@final
@record
class Scope:
    rules: FileRules
    files: FrozenList[PurePosixPath]

    def document(self) -> FrozenOrderedDict[str, object]:
        return FrozenOrderedDict.of({
            **self.rules.document,
            "file_paths": FrozenList(file.as_posix() for file in self.files),
        })


class CompilerScope(StrEnum):
    ROOT = auto()
    OTHER = auto()


def compiler_path(path: PurePath, *, cwd: str) -> str:
    filename = absolute(path.as_posix(), cwd=cwd)
    return normalized(filename)


def scoped(
    rules: FileRules,
    *,
    root_files: OrderedSet[str],
    cwd: PurePath,
    scope: CompilerScope,
) -> FrozenList[Scope]:
    cwd_text = cwd.as_posix()
    files = FrozenList(
        file
        for file in rules.files
        if (compiler_path(file, cwd=cwd_text) in root_files)
        == (scope is CompilerScope.ROOT)
    )
    return (
        FrozenList((Scope(rules=rules, files=files),))
        if files
        else FrozenList()
    )


def partition(
    payload: Headless,
    *,
    root_files: OrderedSet[str],
    cwd: PurePath,
) -> tuple[FrozenList[Scope], FrozenList[Scope]]:
    configs = payload.configs
    return (
        FrozenList(
            found
            for rules in configs
            for found in scoped(
                rules,
                root_files=root_files,
                cwd=cwd,
                scope=CompilerScope.ROOT,
            )
        ),
        FrozenList(
            found
            for rules in configs
            for found in scoped(
                rules,
                root_files=root_files,
                cwd=cwd,
                scope=CompilerScope.OTHER,
            )
        ),
    )


def overrides_for_root[V](
    config: OrderedMapping[str, V],
    *,
    project_config: str,
    program: Iterable[Scope],
    configured_files: Iterable[str],
) -> FrozenOrderedDict[str, str]:
    directory = PurePosixPath(project_config).parent
    linted = FrozenOrderedSet(
        compiler_path(path, cwd=directory.as_posix())
        for scope in program
        for path in scope.files
    )
    redirect = encoded(
        FrozenOrderedDict.of({
            "files": (),
            "references": (FrozenOrderedDict.of({"path": project_config}),),
        }),
    )
    parents = FrozenOrderedSet(PurePosixPath(path).parent for path in linted)
    redirects = FrozenOrderedDict(
        ((parent / "tsconfig.json").as_posix(), redirect)
        for parent in parents
        if parent != directory and parent.is_relative_to(directory)
    )
    listed = FrozenOrderedDict.of({
        **config,
        "include": (),
        "files": FrozenList(FrozenOrderedSet(configured_files) | linted),
    })
    return redirects | FrozenOrderedDict.of({project_config: encoded(listed)})


def declared_roots(given: Overlay) -> Result[FrozenList[str], Malformed]:
    match config := given.resolved:
        case Err(error):
            return Err(error)
        case _:
            merged_path = normalized(given.merged_path.as_posix())
            directory = PurePosixPath(
                merged_path,
            ).parent.as_posix()
            return Ok(
                FrozenList(
                    compiler_path(file, cwd=directory) for file in config.value
                ),
            )


def documents(
    scopes: Iterable[Scope],
) -> Iterator[FrozenOrderedDict[str, object]]:
    return (scope.document() for scope in scopes)


def scoped_payloads[V](
    payload: Headless,
    *,
    overrides: OrderedMapping[str, str],
    config: OrderedMapping[str, V],
    project_config: str,
    given: Overlay,
) -> Result[FrozenList[FrozenOrderedDict[str, object]], Malformed]:
    root_files = FrozenOrderedSet(
        normalized(file) for file in given.included.splitlines()
    )
    root, other = partition(payload, root_files=root_files, cwd=given.cwd)
    others = FrozenList[FrozenOrderedDict[str, object]](
        (
            FrozenOrderedDict.of({
                **payload.document,
                "configs": FrozenList(documents(other)),
                "source_overrides": overrides,
            }),
        )
        if other
        else (),
    )
    if not root:
        return Ok(others)
    match files := declared_roots(given):
        case Err(error):
            return Err(error)
        case _:
            scoped = FrozenOrderedDict[str, object]((
                *(payload.document).items(),
                ("configs", FrozenList(documents(root))),
                (
                    "source_overrides",
                    FrozenOrderedDict.of({
                        **overrides,
                        **overrides_for_root(
                            config,
                            project_config=project_config,
                            program=root,
                            configured_files=files.value,
                        ),
                    }),
                ),
            ))
    return Ok(FrozenList((scoped, *others)))


@std.result.do
def overlay(
    given: Overlay,
    *,
    headless: Result[Headless, Malformed],
) -> std.result.Steps[Outcome, Malformed]:
    merged = yield from given.merged
    config = merged.document
    extended_config, standard_config = merged.extends
    project_config = normalized(extended_config)
    payload = yield from headless

    original_in_project_directory = (
        project_config.removesuffix(".json") + ".standards-original.json"
    )
    merged_config = FrozenOrderedDict.of({
        **config,
        "extends": (original_in_project_directory, standard_config),
    })
    overrides = FrozenOrderedDict.of({
        **payload.source_overrides,
        project_config: encoded(merged_config),
        original_in_project_directory: given.original,
    })
    parts = scoped_payloads(
        payload,
        overrides=overrides,
        config=merged_config,
        project_config=project_config,
        given=given,
    )

    def listed(configs: Iterable[OrderedMapping[str, object]]) -> Outcome:
        lines = FrozenList(map(encoded, configs))
        return listing(lines)

    configs = yield from parts
    return listed(configs)
