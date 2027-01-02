from re import fullmatch
from sys import stderr

from std.collections import FrozenList
from std.command import Argv, executed
from std.result import Err, Ok, Result
from std.runtime import run
from std.schema import Malformed
lazy from std.collections import OrderedSequence

from checks.base.pins import PinName
from checks.plan.tools import installation
from checks.runtime.installed_tools import read_pins, standards
lazy from checks.base.pins import Pins


def command(
    pin: PinName,
    *,
    pins: Pins,
) -> Result[OrderedSequence[str], Malformed]:
    argv = FrozenList.of(installation(pin, pins=pins).split())
    match pin, argv:
        case "SCC", ["go", "install", module] if fullmatch(
            r"github\.com/boyter/scc/v\d+@v\d+\.\d+\.\d+", module
        ) and module.endswith(f"@v{pins.SCC}"):
            return Ok(FrozenList.of(argv))
        case "RUST", [
            "rustup",
            "toolchain",
            "install",
            version,
            "--component",
            components,
            "--target",
            target,
        ] if (
            version == pins.RUST
            and fullmatch(r"nightly-\d{4}-\d{2}-\d{2}", version)
            and fullmatch(r"[a-z][a-z0-9,-]*", components)
            and fullmatch(r"[a-z][a-z0-9-]*", target)
        ):
            return Ok(FrozenList.of(argv))
        case _:
            return Err(
                Malformed(
                    message=f"invalid queue install command for {pin} in checks.toml"
                )
            )


def main() -> int:
    match read_pins(standards()):
        case Err(error):
            _ = stderr.write(f"{error.message}\n")
            return 2
        case found:
            pins = found.value
    for pin in ("SCC", "RUST"):
        match command(pin, pins=pins):
            case Err(error):
                _ = stderr.write(f"{error.message}\n")
                return 2
            case ready:
                argv = ready.value
        match Argv.of(*argv) >> executed > run(core_limit=1):
            case Err(error):
                _ = stderr.write(f"{error}\n")
                return 1
            case Ok(done) if done.status:
                _ = stderr.write(done.stderr.decode(errors="replace"))
                return 1
            case _:
                pass
    return 0
