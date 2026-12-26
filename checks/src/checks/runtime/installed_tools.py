import re
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Final, Never, TypedDict, assert_never
lazy from collections.abc import Iterable, Iterator

import std.effect
import std.files
import std.result
from std.codec import Json, JsonValue, Toml, TomlValue, validated
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok, Result, catching, collected
from std.schema import Malformed
lazy from std.collections import OrderedMapping, OrderedSequence

from checks.base.pin_files import (
    NPM_LOCK,
    NPM_MANIFEST,
    PYPROJECT,
    PYTHON_LOCK,
    PYTHON_VERSION,
    STANDALONE,
)
from checks.base.pins import NPM_TOOLS, PYTHON_TOOLS, Pins, is_pin
from checks.plan.declaration import Finished, Invocation, ProgramLookup
from checks.plan.tools import Availability, Tool, VersionFile, mismatch, probe
from checks.runtime.adapters import completed
lazy from checks.plan.host import Shell
lazy from checks.plan.tools import Requirement

EXACT: Final = re.compile(r"\d+\.\d+\.\d+[A-Za-z0-9.+-]*")


class Pyproject(TypedDict, extra_items=TomlValue):
    tool: FrozenOrderedDict[str, FrozenOrderedDict[str, TomlValue]]


class Distribution(TypedDict, extra_items=TomlValue):
    name: str
    version: str


class PythonLock(TypedDict, extra_items=TomlValue):
    package: FrozenList[Distribution]


class Manifest(TypedDict, extra_items=JsonValue):
    engines: FrozenOrderedDict[str, str]


class NpmPackage(TypedDict, total=False, extra_items=JsonValue):
    version: str


class NpmLock(TypedDict, extra_items=JsonValue):
    packages: FrozenOrderedDict[str, NpmPackage]


class StandaloneTool(TypedDict, closed=True):
    version: str
    install: str


class StandaloneTools(TypedDict, extra_items=TomlValue):
    tools: FrozenOrderedDict[str, StandaloneTool]


def text(home: Path, name: str) -> str:
    return (home / name).read_text(encoding="utf-8")


def source_of(name: str) -> str:
    match name:
        case _ if name in PYTHON_TOOLS:
            return PYTHON_LOCK
        case _ if name in NPM_TOOLS:
            return NPM_LOCK
        case "PYTHON":
            return PYTHON_VERSION
        case "UV":
            return PYPROJECT
        case "NODE":
            return NPM_MANIFEST
        case _:
            return STANDALONE


@std.result.do
def python_versions(
    text: str,
) -> std.result.Steps[FrozenOrderedDict[str, str], Malformed]:
    lock = yield from Toml(PythonLock).parse(text)
    return FrozenOrderedDict[str, str](python_lock_versions(lock))


def python_lock_versions(
    lock: PythonLock,
) -> Iterator[tuple[str, str]]:
    return (
        (pin, package.get("version"))
        for pin, name in PYTHON_TOOLS.items()
        for package in lock.get("package")
        if package.get("name") == name
    )


@std.result.do
def npm_versions(
    text: str,
) -> std.result.Steps[FrozenOrderedDict[str, str], Malformed]:
    lock = yield from Json(NpmLock).parse(text)
    return FrozenOrderedDict[str, str](npm_lock_versions(lock))


def npm_lock_versions(lock: NpmLock) -> Iterator[tuple[str, str]]:
    packages = lock.get("packages")
    return (
        (str(pin), version)
        for pin, name in NPM_TOOLS.items()
        if (package := packages.get(f"node_modules/{name}")) is not None
        and (version := package.get("version")) is not None
    )


def runtime_versions(
    home: Path,
) -> Result[FrozenOrderedDict[str, str], Malformed]:
    python = text(home, PYTHON_VERSION).strip()
    project = Toml(Pyproject).parse(text(home, PYPROJECT))
    node = Json(Manifest).parse(text(home, NPM_MANIFEST))
    match project & node:
        case std.result.Ok(manifests):
            return decoded_versions(manifests, python=python)
        case failure:
            return std.result.Err(failure.error)


def decoded_versions(
    decoded: tuple[Pyproject, Manifest],
    *,
    python: str,
) -> Result[FrozenOrderedDict[str, str], Malformed]:
    configuration, manifest = decoded
    tools = configuration.get("tool")
    uv_settings = tools.get("uv")
    uv = uv_settings.get("required-version") if uv_settings else None
    match uv:
        case str() if uv.startswith("=="):
            pass
        case _:
            return Err(
                Malformed(
                    message=f"{PYPROJECT}: fix: set tool.uv.required-version to an exact ==version"
                )
            )
    engines = manifest.get("engines")
    versions = FrozenOrderedDict[str, str]((
        ("UV", uv.removeprefix("==")),
        ("NODE", engines.get("node", "")),
        ("PYTHON", python),
    ))
    invalid = next(
        (
            name
            for name, value in versions.items()
            if not EXACT.fullmatch(value)
        ),
        None,
    )
    if invalid is not None:
        return Err(
            Malformed(
                message=f"{source_of(invalid)}: fix: set {invalid} to an exact version"
            )
        )
    return Ok(versions)


def resolved_pins(home: Path) -> Result[Pins, Malformed]:
    match collected((
        runtime_versions(home),
        python_versions(text(home, PYTHON_LOCK)),
        npm_versions(text(home, NPM_LOCK)),
    )):
        case std.result.Ok(versions):
            return with_standalone(versions, home=home)
        case failure:
            return std.result.Err(failure.error)


def with_standalone(
    native: OrderedSequence[FrozenOrderedDict[str, str]],
    *,
    home: Path,
) -> Result[Pins, Malformed]:
    match Toml(StandaloneTools).parse(text(home, STANDALONE)):
        case std.result.Ok(tools):
            return pins_from(tools, native=native)
        case failure:
            return std.result.Err(failure.error)


def pins_from(
    standalone: StandaloneTools,
    *,
    native: OrderedSequence[FrozenOrderedDict[str, str]],
) -> Result[Pins, Malformed]:
    tools = standalone.get("tools")
    for name in tools:
        if is_pin(name) and (source := source_of(name)) != STANDALONE:
            return Err(
                Malformed(
                    message=f"{STANDALONE}: {name} is already pinned by {source}; fix: remove it from [tools]",
                )
            )
    runtime, python, npm = native
    versions = (
        runtime
        | python
        | npm
        | FrozenOrderedDict(
            (name, tool.get("version")) for name, tool in tools.items()
        )
    )
    return decode_pins(versions, tools=tools)


def decode_pins(
    versions: OrderedMapping[str, str],
    *,
    tools: OrderedMapping[str, StandaloneTool],
) -> Result[Pins, Malformed]:
    match parsed := validated(versions, Pins):
        case Err(error):
            return Err(
                Malformed(
                    message=f"{error.message}; fix: restore the missing or invalid tool pin in its source",
                )
            )
        case Ok(pins):
            installs = FrozenOrderedDict(
                (name, tool.get("install"))
                for name, tool in tools.items()
                if is_pin(name)
            )
            return Ok(replace(pins, installs=installs))
        case _:
            assert_never(parsed)


def read_pins(home: Path) -> Result[Pins, Malformed]:
    match found := catching(OSError, UnicodeError)(resolved_pins)(home):
        case Ok(pins):
            return Ok(pins)
        case Err(Malformed() as problem):
            return Err(problem)
        case Err(error):
            return Err(
                Malformed(
                    message=f"{error}; fix: restore the missing Standards tool pin source",
                )
            )
        case _:
            assert_never(found)


RUNTIME: Final = FrozenList((
    Tool(
        pin="UV",
        version=FrozenList(("uv", "--version")),
        install="uv self update {}",
    ),
    Tool(
        pin="PYTHON",
        version=FrozenList(("uv", "run", "--no-project", "-q", "python", "-V")),
        install="uv python install {}",
    ),
))


def packaged_pins() -> Path:
    return Path(str(files("checks") / "pins"))


def standards() -> Path:
    package = files("checks")
    module = Path(str(package)).resolve()
    match module.parts[-3:]:
        case ["checks", "src", "checks"]:
            return module.parent.parent.parent
        case _:
            return packaged_pins()


def probed(shell: Shell, *, argv: Iterable[str]) -> std.effect.Effect[Finished]:
    return shell.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=shell.folder.as_posix(),
            env=shell.environment,
        ),
    )


@std.effect.do
def installed(
    shell: Shell,
    *,
    argv: Iterable[str],
) -> std.effect.Steps[str | None, Never]:
    found = yield from probed(shell, argv=argv)
    if found.status != 0:
        return None
    printed = (found.stdout + found.stderr).decode(errors="replace")
    lines = printed.splitlines()
    return next(iter(lines), "")


def required(tool: Tool, *, shell: Shell) -> bool:
    program, *_ = tool.version
    return (
        tool.availability is Availability.REQUIRED
        or shell.tools.locate(
            ProgramLookup(program=program, environment=shell.environment)
        )
        is not None
    )


@std.effect.do
def file_version(
    tool: VersionFile,
    *,
    project: Path,
) -> std.effect.Steps[str | None, Never]:
    path = project / tool.path
    kind = yield from (path >> std.files.file_kind).merged()
    if kind is not std.files.FileKind.REGULAR:
        return None
    match (yield from (path >> std.files.read(str)).merged()):
        case str() as text:
            return tool.decode(text)
        case _:
            return None


@std.effect.do
def first_mismatch(
    shell: Shell,
    *,
    tools: Iterable[Requirement],
    pins: Pins,
    home: Path,
) -> std.effect.Steps[str | None, Never]:
    for tool in tools:
        match tool:
            case VersionFile():
                found = yield from file_version(tool, project=shell.folder)
            case Tool() if required(tool, shell=shell):
                found = yield from installed(shell, argv=probe(tool, pins=pins))
            case _:
                continue
        message = mismatch(
            tool,
            pins=pins,
            found=found,
            source=str(home / source_of(tool.pin)),
        )
        if message is not None:
            return message
    return None


def unpinned(
    shell: Shell,
    *,
    tools: Iterable[Requirement],
    pins: Pins,
    home: Path,
) -> str | None:
    work = first_mismatch(shell, tools=tools, pins=pins, home=home)
    return completed(work)


def interpreter(shell: Shell, *, pins: Pins) -> str | None:
    work = probed(
        shell,
        argv=("uv", "python", "find", "--no-project", pins.PYTHON),
    )
    found = completed(work)
    path = found.stdout.decode(errors="replace").strip()
    if found.status != 0 or not path:
        return None
    return str(Path(path).resolve().parent)


def selected(pins: Pins) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({"UV_PYTHON": pins.PYTHON})
