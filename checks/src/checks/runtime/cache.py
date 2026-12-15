from pathlib import Path
from sys import platform

from checks.plan.tools import cache_parts
lazy from checks.base.collections import ReadableMapping


def cache_root(environment: ReadableMapping[str, str]) -> Path:
    home = environment.get("HOME") or str(Path.home())
    return Path(
        *cache_parts(environment, home=home, windows=platform == "win32"),
    )
