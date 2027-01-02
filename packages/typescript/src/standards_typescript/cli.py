import sys
from pathlib import Path
lazy from typing import TextIO

from std.collections import FrozenList
from std.result import Err, Ok
from std.runtime import run
from std.schema import Malformed
lazy from std.collections import OrderedSequence

from standards_typescript.languages.tsgolint import requested
from standards_typescript.languages.typescript import TSGOLINT


def launched(given: OrderedSequence[str], *, stdin: TextIO, cwd: Path) -> int:
    match requested(given, stdin=stdin, cwd=cwd) > run(core_limit=1):
        case Err(OSError() as error):
            raise error
        case Err(Malformed(message=message)):
            _ = sys.stderr.write(f"{TSGOLINT}: {message}\n")
            return 1
        case Ok(int() as status):
            return status
        case _:
            told = (
                f"{TSGOLINT}: run it through the TypeScript lint, which gives"
                " it the file of its settings\n"
            )
            _ = sys.stderr.write(told)
            return 2


def main() -> int:
    _, *given = sys.argv
    return launched(FrozenList.of(given), stdin=sys.stdin, cwd=Path.cwd())
