import sys
from pathlib import Path
from typing import Final

from std.collections import FrozenList

from standards_rust.languages import modules
from standards_rust.languages.resolved import configured_inventory

USAGE: Final = (
    "python -m standards_rust inventory PROJECT OUTPUT\n"
    "python -m standards_rust modules PROJECT [--min-children N]\n"
)


def main() -> int:
    match sys.argv:
        case [_, "inventory", project, output]:
            return configured_inventory(
                project=Path(project), output=Path(output)
            )
        case [_, "modules", *arguments]:
            return modules.main(FrozenList(arguments))
        case [_, "--help"]:
            _ = sys.stdout.write(USAGE)
            return 0
        case _:
            _ = sys.stderr.write(USAGE)
            return 2
