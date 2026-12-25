from functools import lru_cache, partial
from gzip import BadGzipFile, decompress
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from sys import platform, version
from typing import Final, final
from zlib import error
lazy from collections.abc import Iterable, Iterator

import std.files
from librarian.core.digests import (
    Digest,
    chunks_digest,
    content_digest,
    source_chunks,
)
from std import blocking
from std.collections import FrozenList
from std.effect import effect
from std.record import record
from std.result import Err, Ok, Result, catching

AST_GREP: Final = "0.42.1"
WASMTIME: Final = "51.0.0"
SYNTAX: Final = (
    "60b25e6966e7db93cf12f8b89a566ddf894143a9dc54f4a949e4f5be706fdc41"
)
HOME: Final = Path(__file__).parent


@final
@record
class Runtime:
    program: bytes
    identity: Digest


@lru_cache(maxsize=1)
def unpacked(archive: bytes) -> bytes | None:
    program = decompress(archive)
    return program if content_digest(program) == SYNTAX else None


def runtime_chunks(paths: Iterable[Path]) -> Iterator[bytes]:
    yield from source_chunks("python", data=version.encode())
    yield from source_chunks("platform", data=platform.encode())
    yield from source_chunks("wasmtime", data=WASMTIME.encode())
    yield from source_chunks("syntax", data=SYNTAX.encode())
    for path in paths:
        yield from source_chunks(path.name, data=path.read_bytes())


@catching(PackageNotFoundError, OSError, BadGzipFile, error, EOFError)
def loaded(
    scanner: str,
    *,
    archive: bytes,
    adapters: Iterable[Path],
) -> Runtime | None:
    if scanner != AST_GREP:
        return None
    engine = distribution("wasmtime")
    if engine.version != WASMTIME:
        return None
    files = FrozenList(
        Path(str(resolved))
        for path in sorted(engine.files or ())
        if path.suffix in {".py", ".so", ".dylib", ".dll"}
        for resolved in (engine.locate_file(path),)
    )
    if not any(path.suffix != ".py" for path in files):
        return None
    program = unpacked(archive)
    if program is None:
        return None
    paths = (Path(__file__), HOME / "wasm.py", *adapters, *files)
    return Runtime(
        program=program, identity=chunks_digest(runtime_chunks(paths))
    )


@effect
async def syntax_runtime(
    scanner: str,
    *,
    adapters: Iterable[Path],
) -> Result[Runtime | None, OSError | PackageNotFoundError | error | EOFError]:
    match await ((HOME / "syntax.wasm.gz") >> std.files.read(bytes)):
        case Ok(archive):
            return await blocking.call(
                partial(loaded, scanner, archive=archive, adapters=adapters)
            )
        case failure:
            return Err(failure.error)
