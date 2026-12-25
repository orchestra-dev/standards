from argparse import ArgumentParser
from gzip import compress, decompress
from os import environ
from pathlib import Path
from subprocess import CalledProcessError
from sys import stderr
from typing import Final, final

from librarian.core.digests import content_digest
from std.collections import FrozenList, FrozenOrderedDict
from std.command import executed
from std.files import read, write
from std.result import raised
from std.runtime import run
lazy from std.collections import OrderedSequence

from checks.runtime.installed_tools import read_pins
from checks.runtime.wasm_assets import AST_GREP, SYNTAX

ROOT: Final = Path(__file__).parent.parent.parent.parent
TARGET: Final = "wasm32-wasip1"
MODULE: Final = "standards_syntax.wasm"
ASSET: Final = ROOT / "checks/src/checks/runtime/syntax.wasm.gz"
LICENSES: Final = ROOT / "checks/src/checks/runtime/syntax.licenses.gz"


@final
class Options:
    check: bool = False


def settings() -> FrozenOrderedDict[str, str]:
    wasi = Path(environ.get("WASI_SYSROOT", "/usr"))
    home = Path(environ.get("CARGO_HOME", Path.home() / ".cargo"))
    registry = home / "registry/src"
    rust = f"--remap-path-prefix={registry}=registry --remap-path-prefix={ROOT}=standards"
    headers = wasi / "include/wasm32-wasi"
    flags = f"-isystem {headers} -ffile-prefix-map={registry}=registry"
    return FrozenOrderedDict.of({
        "CC_wasm32_wasip1": "clang-18",
        "AR_wasm32_wasip1": "llvm-ar-18",
        "CFLAGS_wasm32_wasip1": flags,
        "RUSTFLAGS": rust,
        "CARGO_PROFILE_RELEASE_STRIP": "symbols",
    })


def command(arguments: OrderedSequence[str]) -> bytes:
    invocation = executed(FrozenList(arguments), cwd=ROOT, env_add=settings())
    result = raised(invocation > run)
    if result.stderr:
        _ = stderr.buffer.write(result.stderr)
    if result.status:
        raise CalledProcessError(
            result.status, result.argv, stderr=result.stderr
        )
    return result.stdout


def notices(toolchain: str) -> bytes:
    text = raised((ROOT / "syntax/LICENSES") >> read(bytes) > run)
    lock = raised((ROOT / "Cargo.lock") >> read(bytes) > run)
    if content_digest(lock).encode() not in text:
        message = (
            "refresh the dependency notices in syntax/LICENSES for Cargo.lock"
        )
        raise ValueError(message)
    arguments = FrozenList(("rustc", f"+{toolchain}", "--print", "sysroot"))
    home = command(arguments).decode().strip()
    standard = Path(home) / "share/doc/rust/COPYRIGHT-library.html"
    return text + b"\n" + raised(standard >> read(bytes) > run)


def build(toolchain: str) -> bytes:
    arguments = FrozenList((
        "cargo",
        f"+{toolchain}",
        "build",
        "--locked",
        "--release",
        "--package",
        "standards-syntax",
        "--target",
        TARGET,
    ))
    _ = command(arguments)
    target = Path(environ.get("CARGO_TARGET_DIR", "target"))
    artifact = ROOT / target / TARGET / "release" / MODULE
    return raised(artifact >> read(bytes) > run)


def packaged(compiled: bytes, *, licenses: bytes) -> bool:
    bundled = raised(LICENSES >> read(bytes) > run)
    saved = raised(ASSET >> read(bytes) > run)
    return (
        decompress(bundled) == licenses
        and decompress(saved) == compiled
        and content_digest(compiled) == SYNTAX
    )


def main() -> int:
    parser = ArgumentParser()
    _ = parser.add_argument("--check", action="store_true")
    options = Options()
    _ = parser.parse_args(namespace=options)
    pins = raised(read_pins(ROOT))
    if pins.AST_GREP != AST_GREP:
        parser.error(
            "synchronize the ast-grep crate versions and the Standards pin"
        )
    compiled = build(pins.RUST)
    digest = content_digest(compiled)
    licenses = notices(pins.RUST)
    if options.check:
        if not packaged(compiled, licenses=licenses):
            parser.error(
                f"rebuild the syntax module and licenses and set SYNTAX to {digest}"
            )
    else:
        archive = compress(compiled, compresslevel=9, mtime=0)
        packed = compress(licenses, compresslevel=9, mtime=0)
        raised(packed >> write(bytes, mode="replace") >> LICENSES > run)
        raised(archive >> write(bytes, mode="replace") >> ASSET > run)
        if digest != SYNTAX:
            _ = stderr.write(
                f"Set SYNTAX in checks.runtime.wasm_assets to {digest}\n"
            )
    return 0
