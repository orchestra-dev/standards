from enum import Enum, auto
from importlib import resources
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
from typing import assert_never, final
lazy from collections.abc import Iterable, Iterator

import std.files
from librarian.core.dependencies import Git
from librarian.shell.manifests import read_lock
from librarian.shell.process_inputs import InputTree, input_snapshot
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.record import record
from std.result import Ok, catching, raised
from std.runtime import run
lazy from librarian.shell.process_inputs import InputSnapshot
lazy from std.collections import OrderedSequence

from checks.base.pin_files import PIN_FILES, PYPROJECT
from checks.plan.declaration import GuidanceSources, RuleUse
from checks.runtime.installed_tools import packaged_pins
from checks.runtime.keying import Input, input_digest
lazy from checks.base.sides import Languages
lazy from checks.plan.declaration import AdapterSource, Check


def installed_revisions(root: Path) -> OrderedMapping[str, str]:
    match root / "uv.lock" >> std.files.read(bytes) > run(core_limit=1):
        case Ok(lock):
            return FrozenOrderedDict(
                (str(package.name), source.commit)
                for package in read_lock(lock).sources
                if isinstance(source := package.source, Git) and source.commit
            )
        case _:
            return FrozenOrderedDict()


@catching(PackageNotFoundError)
def wheel_identity(name: str) -> str:
    found = distribution(name)
    module = name.replace("-", "_")
    files = sorted(found.files or ())
    shipped = (
        Input(kind="wheel", name=path.as_posix(), value=hash_.value)
        for path in files
        if path.is_relative_to(module) and (hash_ := path.hash) is not None
    )
    return input_digest(FrozenList(shipped))


def distribution_identity(
    name: str,
    *,
    revisions: OrderedMapping[str, str],
) -> str | None:
    if revision := revisions.get(name):
        return revision
    match wheel_identity(name):
        case Ok(digest):
            return digest
        case _:
            return None


def installed_identity(root: Path, *, language: str) -> str:
    revisions = installed_revisions(root)
    names = ("checks", f"standards-{language}")
    return ",".join(
        f"{name}@{identity}"
        for name in names
        if (identity := distribution_identity(name, revisions=revisions))
        is not None
    )


class Section(Enum):
    IMPLEMENTATION = auto()
    DEFINITION = auto()
    SCANNER = auto()
    EXAMPLE = auto()


def section(path: Path, *, catalogs: OrderedSequence[Path]) -> Section:
    if path in catalogs:
        return Section.SCANNER
    folder = path.parent if path.suffix == ".yml" else path
    if not any(folder.parent == config.parent for config in catalogs):
        return Section.IMPLEMENTATION
    match folder.name:
        case "rules":
            return Section.DEFINITION
        case "utils":
            return Section.SCANNER
        case "tests":
            return Section.EXAMPLE
        case _:
            return Section.IMPLEMENTATION


def snapshot(source: InputTree | Path) -> InputSnapshot:
    captured = raised(input_snapshot(source))
    if captured is None:
        root = source.root if isinstance(source, InputTree) else source
        message = f"could not account for every Standards input under {root}"
        raise ValueError(message)
    return captured


def single(root: Path, *, name: str) -> Input:
    captured = snapshot(root / name)
    (file,) = captured.files.values()
    return Input(file.mode, name, file.content)


def package_files(root: Path) -> Iterator[Input]:
    if root.parent.name == "src":
        yield single(root.parent.parent, name=PYPROJECT)
    tree = InputTree(
        root=root,
        trees=FrozenOrderedSet((PurePosixPath(),)),
        omit_directories=FrozenOrderedSet(("__pycache__",)),
    )
    captured = snapshot(tree)
    for folder in captured.directories:
        yield Input("directory", folder.as_posix(), "")
    for path, file in captured.files.items():
        yield Input(file.mode, path.as_posix(), file.content)


def language_files(languages: Languages) -> Iterator[Input]:
    for language, selectors in languages.items():
        for source in selectors.files:
            yield Input("source", language, str(source))
        for test in selectors.tests:
            yield Input("test", language, str(test))


def shared_inputs(home: Path) -> Iterator[Input]:
    for name in ("checks", "standards_cli"):
        module = resources.files(name)
        root = Path(str(module))
        entries = FrozenList(package_files(root))
        yield Input("package", name, input_digest(entries))
    if home != packaged_pins():
        for pin in PIN_FILES:
            yield single(home, name=pin)


@final
@record
class AdapterInputs:
    implementation: str
    definitions: str
    scanner: str
    examples: str

    def selected(self, use: RuleUse) -> Iterator[Input]:
        yield Input("adapter", "implementation", self.implementation)
        if use in {RuleUse.DEFINITIONS, RuleUse.SCAN}:
            yield Input("catalog", "definitions", self.definitions)
        if use is RuleUse.SCAN:
            yield Input("catalog", "scanner", self.scanner)

    def teaching(self) -> str:
        return input_digest(
            FrozenList((
                *self.selected(RuleUse.DEFINITIONS),
                Input("catalog", "examples", self.examples),
            ))
        )


def adapter_inputs(source: AdapterSource) -> AdapterInputs:
    if any(
        not config.is_relative_to(source.root) or ".." in config.parts
        for config in source.catalogs
    ):
        message = f"rule configuration outside the package at {source.root}"
        raise ValueError(message)
    entries = FrozenList(
        (section(source.root / item.name, catalogs=source.catalogs), item)
        for item in package_files(source.root)
    )

    def digest(group: Section) -> str:
        return input_digest(
            FrozenList(item for area, item in entries if area is group)
        )

    return AdapterInputs(
        implementation=digest(Section.IMPLEMENTATION),
        definitions=digest(Section.DEFINITION),
        scanner=digest(Section.SCANNER),
        examples=digest(Section.EXAMPLE),
    )


@final
@record
class LocalSources:
    shared: str
    adapter: AdapterInputs
    guidance: FrozenOrderedDict[AdapterSource, str]

    def _inputs(self, check: Check) -> Iterator[Input]:
        yield Input("shared", "runtime", self.shared)
        for checker in check.checkers:
            yield Input("checker", str(checker.module), checker.qualname)
        match check.rule_use:
            case RuleUse() as use:
                yield from self.adapter.selected(use)
            case GuidanceSources(sources=packages):
                yield from self.adapter.selected(RuleUse.NONE)
                for source in packages:
                    if (
                        source is None
                        or (digest := self.guidance.get(source)) is None
                    ):
                        message = (
                            "missing Standards inputs for generated guidance"
                        )
                        raise ValueError(message)
                    yield Input("guidance", source.root.name, digest)
            case _:
                assert_never(check.rule_use)

    def identity(self, check: Check) -> str:
        entries = FrozenList(self._inputs(check))
        return input_digest(entries)


@final
@record
class CommandSources:
    runtime: str
    adapters: FrozenOrderedDict[AdapterSource, AdapterInputs]

    def inputs(self, source: AdapterSource) -> AdapterInputs:
        match self.adapters.get(source):
            case None:
                message = f"no Standards source snapshot for {source.root}"
                raise ValueError(message)
            case found:
                return found


@catching(OSError, ValueError, RuntimeError, ModuleNotFoundError)
def command_sources(
    home: Path,
    *,
    adapters: Iterable[AdapterSource],
) -> CommandSources:
    shared = FrozenList(shared_inputs(home))
    return CommandSources(
        runtime=input_digest(shared),
        adapters=FrozenOrderedDict(
            (source, adapter_inputs(source))
            for source in FrozenOrderedSet(adapters)
        ),
    )


@catching(OSError, ValueError, RuntimeError, ModuleNotFoundError)
def local_sources(
    home: Path,
    *,
    languages: Languages,
    adapter: AdapterSource,
    checks: OrderedSequence[Check],
    command: CommandSources | None = None,
) -> LocalSources:
    providers = FrozenOrderedSet(
        source
        for check in checks
        if isinstance(check.rule_use, GuidanceSources)
        for source in check.rule_use.sources
    )
    if None in providers:
        message = "an enabled language has no declared Standards sources"
        raise ValueError(message)
    declared = FrozenOrderedSet(
        source for source in providers if source is not None
    )
    sources = command or raised(
        command_sources(home, adapters=(adapter, *declared))
    )
    common = FrozenList((
        Input("package", "runtime", sources.runtime),
        *language_files(languages),
    ))
    return LocalSources(
        shared=input_digest(common),
        adapter=sources.inputs(adapter),
        guidance=FrozenOrderedDict(
            (source, sources.inputs(source).teaching()) for source in declared
        ),
    )
