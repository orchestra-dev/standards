import pytest
from checks.base.pins import Pins
from checks.runtime.queue_tools.program import command
from standards_testkit.helpers import PINS, ok
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, to
from std.result import Err
lazy from checks.base.pins import PinName


def test_the_queue_reads_versions_and_install_templates_from_the_pins() -> None:
    pins = amend(
        PINS,
        to(
            Pins,
            SCC="5.3.2",
            RUST="nightly-2026-12-03",
            installs=FrozenOrderedDict[PinName, str]((
                *PINS.installs.items(),
                ("SCC", "go install github.com/boyter/scc/v5@v{}"),
            )),
        ),
    )
    assert ok(command("SCC", pins=pins)) == (
        "go",
        "install",
        "github.com/boyter/scc/v5@v5.3.2",
    )
    assert ok(command("RUST", pins=pins)) == (
        "rustup",
        "toolchain",
        "install",
        pins.RUST,
        "--component",
        "clippy,rustfmt,rust-analyzer,rustc-dev,llvm-tools-preview",
        "--target",
        "wasm32v1-none",
    )


@pytest.mark.parametrize(
    ("pin", "install"),
    FrozenList((
        ("SCC", "sh -c invalid"),
        ("SCC", "go install github.com/unknown/scc/v4@v{}"),
        ("SCC", "go install github.com/boyter/scc/v4@v9.9.9"),
        ("SCC", "go install github.com/boyter/scc/v4@v{} ; other"),
        (
            "RUST",
            "rustup toolchain install {} --component missing --target --help",
        ),
    )),
)
def test_the_queue_rejects_unrecognised_install_commands(
    pin: PinName,
    install: str,
) -> None:
    pins = amend(
        PINS,
        to(
            Pins,
            installs=FrozenOrderedDict[PinName, str]((
                *PINS.installs.items(),
                (pin, install),
            )),
        ),
    )
    assert isinstance(command(pin, pins=pins), Err)
