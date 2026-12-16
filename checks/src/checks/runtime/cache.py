from pathlib import Path
from sys import platform

lazy from std.collections import OrderedMapping

from checks.plan.tools import CachePlatform, cache_parts


def cache_root(environment: OrderedMapping[str, str]) -> Path:
    home = environment.get("HOME") or str(Path.home())
    return Path(
        *cache_parts(
            environment,
            home=home,
            platform=CachePlatform.WINDOWS
            if platform == "win32"
            else CachePlatform.POSIX,
        ),
    )
