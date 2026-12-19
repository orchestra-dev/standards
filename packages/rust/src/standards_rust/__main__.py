import sys

from std.collections import FrozenList

from standards_rust.languages import modules
from standards_rust.languages.resolved import INVENTORY_USAGE, main

if __name__ == "__main__":
    match sys.argv:
        case [_, "modules", *arguments]:
            raise SystemExit(modules.main(FrozenList(arguments)))
        case [_, "--help"]:
            _ = sys.stdout.write(
                INVENTORY_USAGE
                + "python -m standards_rust modules PROJECT [--min-children N]\n"
            )
        case _:
            raise SystemExit(main())
