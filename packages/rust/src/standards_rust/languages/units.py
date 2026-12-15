from typing import Final

from checks.plan.units import (
    EXCEPTED,
    PartScope,
    PerFile,
    PerPart,
    Units,
    at_root,
    nearest,
)
from librarian.core.units import Interface
from std.collections import FrozenList

CARGO: Final = "Cargo.toml"
TOOLCHAIN: Final = nearest("rust-toolchain.toml")
LOCK: Final = at_root("Cargo.lock")
EDITION: Final = FrozenList((
    nearest(CARGO, "package", "edition"),
    at_root(CARGO, "workspace", "package", "edition"),
    TOOLCHAIN,
))
COMPILED: Final = FrozenList((nearest(CARGO, "features"), LOCK, *EDITION))
LINTS: Final = FrozenList((
    nearest(CARGO, "lints"),
    at_root(CARGO, "workspace", "lints"),
    at_root("clippy.toml"),
    at_root(".clippy.toml"),
))
LAYER: Final = nearest(CARGO, "package", "metadata", "standards")

FORMAT: Final = Units(
    grain=PerFile(),
    config=FrozenList((
        nearest("rustfmt.toml"),
        nearest(".rustfmt.toml"),
        *EDITION,
    )),
    tool="rustfmt",
)
LINT: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((*COMPILED, *LINTS)),
    tool="clippy",
)
CORE: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((*COMPILED, *LINTS, LAYER, EXCEPTED)),
)
API: Final = Units(
    grain=PerFile(reach=Interface()),
    config=FrozenList((*COMPILED, LAYER, EXCEPTED)),
)
CRATES: Final = Units(
    grain=PerPart(scope=PartScope.WHOLE),
    config=FrozenList((TOOLCHAIN, LOCK)),
)
