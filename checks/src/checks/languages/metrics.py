from importlib import resources
from pathlib import Path
from typing import Final

from std.collections import FrozenList

from checks.languages.judging import checkers_of
from checks.plan.declaration import Check, Command
from checks.plan.tools import Tool
lazy from checks.plan.declaration import Context

SCC: Final = Tool(
    pin="SCC",
    version=FrozenList(("scc", "--version")),
)


UNCOUNTED: Final = ".git,mutants,mutants.out,mutants.out.old,.stryker-tmp"


def duplication(context: Context, *, formats: str) -> Check:
    config = Path(str(resources.files("checks") / "jscpd.json")).as_posix()
    return Check(
        name="duplication",
        checkers=checkers_of(duplication),
        run=Command(
            argv=FrozenList((
                "npx",
                "-y",
                f"jscpd@{context.pins.JSCPD}",
                "--config",
                config,
                "--format",
                formats,
                "--silent",
                ".",
            )),
        ),
        tools=FrozenList(("JSCPD",)),
        shipped=FrozenList((config,)),
    )


def volume(extensions: str) -> Check:
    return Check(
        name="volume",
        checkers=checkers_of(volume),
        run=Command(
            argv=FrozenList((
                "scc",
                "--exclude-dir",
                UNCOUNTED,
                "--include-ext",
                extensions,
                "--no-cocomo",
                ".",
            )),
        ),
        tools=FrozenList(("SCC",)),
    )
