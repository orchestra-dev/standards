from pathlib import Path
from sys import platform

from librarian.shell.execution import Workers
lazy from std.collections import OrderedMapping

from checks.plan.tools import CachePlatform, cache_parts


def cache_root(environment: OrderedMapping[str, str]) -> Path:
    home = environment.get("HOME") or str(Path.home())
    parts = cache_parts(
        environment,
        home=home,
        platform=CachePlatform.WINDOWS
        if platform == "win32"
        else CachePlatform.POSIX,
    )
    return Path(*parts)


def workers(environment: OrderedMapping[str, str]) -> Workers:
    return Workers(folder=cache_root(environment) / "slots")
