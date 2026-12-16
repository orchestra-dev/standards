from pathlib import Path, PurePosixPath
lazy from collections.abc import Iterable, Iterator

from checks.plan.skills import CoreSettings, Linter, Profile
from checks.runtime.package import Teaching
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
)
from std.files import read_bytes
from std.result import Ok, raised
from std.runtime import run
lazy from checks.base.exceptions import RuleId
lazy from checks.base.guidance import Guided

from standards_python.languages.files import read_regular
from standards_python.languages.payloads import decode_pyproject
from standards_python.rules.purity import PYPROJECT, core_modules
lazy from standards_python.rules.pyproject import Basedpyright, Ruff


def listed(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def ruff_lines(ruff: Ruff) -> Iterator[str]:
    lint = ruff.lint
    if "ALL" in lint.select:
        yield f"Every ruff rule is on, except {listed(lint.ignore)}."
    yield from (
        f"`pylint.{name}` is {limit}."
        for name, limit in lint.pylint_limits.items()
    )
    if lint.banned_apis:
        yield f"These APIs are banned: {listed(lint.banned_apis)}."


def checker_lines(checker: Basedpyright) -> Iterator[str]:
    if checker.type_checking_mode is not None:
        yield f"basedpyright checks in `{checker.type_checking_mode}` mode."


def profiles(text: str) -> Iterator[Profile]:
    match decode_pyproject(text):
        case Ok(found):
            tools = found.tools
        case _:
            return iter(())
    return (
        profile
        for profile in (
            Profile(
                tool=Linter.RUFF,
                summary=FrozenList(ruff_lines(tools.ruff or Ruff())),
            ),
            Profile(
                tool=Linter.BASEDPYRIGHT,
                summary=FrozenList(
                    checker_lines(tools.basedpyright or Basedpyright()),
                ),
            ),
        )
        if profile.summary
    )


def teaching(
    home: str,
    *,
    configs: Iterable[str],
    core_configs: Iterable[str],
    profile: str,
    guided: OrderedMapping[RuleId, Guided],
) -> Teaching:
    path = Path(home, profile)
    return Teaching(
        configs=FrozenList(Path(home, config).as_posix() for config in configs),
        core_configs=FrozenList(
            Path(home, config).as_posix() for config in core_configs
        ),
        guided=FrozenOrderedDict(guided.items()),
        profiles=FrozenList(
            profiles(raised(run(read_bytes(path), core_limit=1)).decode())
        ),
        sources=FrozenList((path.as_posix(),)),
    )


def core_settings(root: str, /, *, part: str) -> CoreSettings | None:
    folder = PurePosixPath(part)
    source = folder / PYPROJECT
    path = Path(root, source)
    contents = raised(run(read_regular(path), core_limit=1))
    if contents is None:
        return None
    match decode_pyproject(contents.decode()):
        case Ok(found) if modules := core_modules(found):
            return CoreSettings(
                part=folder,
                source=source,
                modules=FrozenList(FrozenOrderedSet(modules)),
                pure=found.tools.pure,
            )
        case _:
            return None
