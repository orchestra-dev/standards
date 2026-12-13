from typing import Final

from std.collections import FrozenList

NPX: Final = FrozenList(("npx", "--no-install"))


def vitest_argv(config: str, *, report: str) -> FrozenList[str]:
    return FrozenList((
        *NPX,
        "vitest",
        "run",
        *((f"--config={config}",) if config else ()),
        "--mode",
        "full",
        "--reporter=verbose",
        "--reporter=json",
        f"--outputFile.json={report}",
        "--includeTaskLocation",
    ))


def stryker_argv(config: str) -> FrozenList[str]:
    return FrozenList((*NPX, "stryker", "run", config))
