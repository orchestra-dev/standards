from typing import Final

from checks.plan.units import (
    EXCEPTED,
    AncestorConfig,
    Config,
    PartScope,
    PerFile,
    PerPart,
    Units,
    at_root,
    config_names,
    nearest,
)
from librarian.core.tree import Segment
from librarian.core.units import Interface
from std.collections import FrozenList

CARGO: Final = "Cargo.toml"
CARGO_CONFIGS: Final = config_names(
    CARGO, "rust-toolchain.toml", "rust-toolchain"
)
CLIPPY_CONFIGS: Final = ("clippy.toml", ".clippy.toml")
RUSTFMT_CONFIGS: Final = ("rustfmt.toml", ".rustfmt.toml")
TOOLCHAIN: Final = nearest("rust-toolchain.toml")
LOCK: Final = at_root("Cargo.lock")
EDITION: Final = FrozenList((
    nearest(CARGO, "package", "edition"),
    at_root(CARGO, "workspace", "package", "edition"),
    TOOLCHAIN,
))
COMPILED: Final = FrozenList((nearest(CARGO, "features"), LOCK, *EDITION))
LINTS: Final = FrozenList((at_root(CARGO, "workspace", "lints"),))
CLIPPY_INPUTS: Final = FrozenList((
    nearest(CARGO, "lints"),
    Config(
        file=AncestorConfig(
            marker=Segment(CARGO),
            names=FrozenList(map(Segment, CLIPPY_CONFIGS)),
        )
    ),
))
LAYER: Final = nearest(CARGO, "package", "metadata", "standards")

FORMAT: Final = Units(
    grain=PerFile(),
    config=FrozenList((
        *(nearest(name) for name in RUSTFMT_CONFIGS),
        *EDITION,
    )),
    tool="rustfmt",
    configs=CARGO_CONFIGS | config_names(*RUSTFMT_CONFIGS),
)
LINT: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((*COMPILED, *LINTS)),
    file_config=CLIPPY_INPUTS,
    tool="clippy",
    configs=CARGO_CONFIGS,
)
CORE: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((*COMPILED, *LINTS, LAYER, EXCEPTED)),
    file_config=CLIPPY_INPUTS,
)
API: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((*COMPILED, LAYER, EXCEPTED)),
)
CRATES: Final = Units(
    grain=PerPart(scope=PartScope.WHOLE),
    config=FrozenList((TOOLCHAIN, LOCK)),
    configs=CARGO_CONFIGS,
)
