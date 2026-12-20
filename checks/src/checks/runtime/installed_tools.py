import re
from dataclasses import replace
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Final, TypedDict, assert_never
lazy from collections.abc import Iterable, Iterator

from pydantic import with_config
from std.codec import as_type, json, toml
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
from checks.base.pins import NPM_TOOLS, Budgets, Pins, is_pin
from checks.plan.declaration import Finished, Invocation, ProgramLookup
from checks.plan.tools import Availability, Tool, mismatch, probe
lazy from checks.runtime.shell import Shell

EXACT: Final = re.compile(r"\d+\.\d+\.\d+[A-Za-z0-9.+-]*")
PYTHON_TOOLS: Final = FrozenOrderedDict.of({
    "ACTIONLINT": "actionlint-py",
    "AST_GREP": "ast-grep-cli",
    "BASEDPYRIGHT": "basedpyright",
    "IMPORT_LINTER": "import-linter",
    "RUFF": "ruff",
    "SHELLCHECK": "shellcheck-py",
    "VULTURE": "vulture",
})


@with_config(strict=True)
class Pyproject(TypedDict, extra_items=toml.Value):
    tool: FrozenOrderedDict[str, FrozenOrderedDict[str, toml.Value]]


class Distribution(TypedDict, extra_items=toml.Value):
    name: str
    version: str


@with_config(strict=True)
class PythonLock(TypedDict, extra_items=toml.Value):
    package: FrozenList[Distribution]


class Manifest(TypedDict, extra_items=json.Value):
    engines: FrozenOrderedDict[str, str]


class NpmPackage(TypedDict, total=False, extra_items=json.Value):
    version: str


class NpmLock(TypedDict, extra_items=json.Value):
    packages: FrozenOrderedDict[str, NpmPackage]


class StandaloneTool(TypedDict, closed=True):
    version: str
    install: str


@with_config(strict=True)
class StandaloneTools(TypedDict, extra_items=toml.Value):
    tools: FrozenOrderedDict[str, StandaloneTool]
    budgets: Budgets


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


def python_versions(
    text: str,
) -> Result[FrozenOrderedDict[str, str], Malformed]:
    return (
        as_type[toml.Text[PythonLock]](text)
        >> python_lock_versions
        >> FrozenOrderedDict[str, str]
    )


def python_lock_versions(
    lock: toml.Text[PythonLock],
) -> Iterator[tuple[str, str]]:
    return (
        (pin, package.get("version"))
        for pin, name in PYTHON_TOOLS.items()
        for package in lock.get("package")
        if package.get("name") == name
    )


def npm_versions(text: str) -> Result[FrozenOrderedDict[str, str], Malformed]:
    return (
        json.decode(text)
        >> as_type[NpmLock]
        >> npm_lock_versions
        >> FrozenOrderedDict[str, str]
    )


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
    project = as_type[toml.Text[Pyproject]](text(home, PYPROJECT))
    node = json.decode(text(home, NPM_MANIFEST)) >> as_type[Manifest]
    return (project & node) >> partial(decoded_versions, python=python)


def decoded_versions(
    decoded: tuple[toml.Text[Pyproject], Manifest],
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
    native = collected((
        runtime_versions(home),
        python_versions(text(home, PYTHON_LOCK)),
        npm_versions(text(home, NPM_LOCK)),
    ))
    return native >> partial(with_standalone, home=home)


def with_standalone(
    native: OrderedSequence[FrozenOrderedDict[str, str]],
    *,
    home: Path,
) -> Result[Pins, Malformed]:
    standalone = as_type[toml.Text[StandaloneTools]](text(home, STANDALONE))
    return standalone >> partial(pins_from, native=native)


def pins_from(
    standalone: toml.Text[StandaloneTools],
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
    return decode_pins(versions, tools=tools, budgets=standalone.get("budgets"))


def decode_pins(
    versions: OrderedMapping[str, str],
    *,
    tools: OrderedMapping[str, StandaloneTool],
    budgets: Budgets,
) -> Result[Pins, Malformed]:
    provided = FrozenOrderedDict.of({**versions, "budgets": budgets})
    match parsed := as_type[Pins](provided):
        case Err(error):
            return Err(
                Malformed(
                    message=f"{error.message}; fix: restore the missing or invalid tool pin in its source",
                )
            )
        case Ok(pins):
            return Ok(
                replace(
                    pins,
                    installs=FrozenOrderedDict(
                        (name, tool.get("install"))
                        for name, tool in tools.items()
                        if is_pin(name)
                    ),
                )
            )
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
    module = Path(str(files("checks"))).resolve()
    match module.parts[-3:]:
        case ["checks", "src", "checks"]:
            return module.parent.parent.parent
        case _:
            return packaged_pins()


def probed(shell: Shell, *, argv: Iterable[str]) -> Finished:
    return shell.tools.run(
        Invocation(
            argv=FrozenList(argv),
            cwd=shell.folder.as_posix(),
            env=shell.environment,
        ),
    )


def installed(shell: Shell, *, argv: Iterable[str]) -> str | None:
    found = probed(shell, argv=argv)
    if found.status != 0:
        return None
    printed = (found.stdout + found.stderr).decode(errors="replace")
    return next(iter(printed.splitlines()), "")


def required(tool: Tool, *, shell: Shell) -> bool:
    program, *_ = tool.version
    return (
        tool.availability is Availability.REQUIRED
        or shell.tools.locate(
            ProgramLookup(program=program, environment=shell.environment)
        )
        is not None
    )


def unpinned(
    shell: Shell,
    *,
    tools: Iterable[Tool],
    pins: Pins,
    home: Path,
) -> str | None:
    return next(
        (
            message
            for tool in tools
            if required(tool, shell=shell)
            if (
                message := mismatch(
                    tool,
                    pins=pins,
                    found=installed(shell, argv=probe(tool, pins=pins)),
                    source=str(home / source_of(tool.pin)),
                )
            )
            is not None
        ),
        None,
    )


def interpreter(shell: Shell, *, pins: Pins) -> str | None:
    found = probed(
        shell,
        argv=("uv", "python", "find", "--no-project", pins.PYTHON),
    )
    path = found.stdout.decode(errors="replace").strip()
    if found.status != 0 or not path:
        return None
    return str(Path(path).resolve().parent)


def selected(pins: Pins) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict.of({"UV_PYTHON": pins.PYTHON})
