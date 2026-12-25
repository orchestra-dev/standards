from functools import lru_cache
from io import BytesIO
from typing import Final, Never, final
lazy from collections.abc import Callable

import wasmtime
from std.record import stateful
from std.result import catching
lazy from librarian.core.digests import Digest

PROTOCOL: Final = "typst_env"
REQUEST: Final = "wasm_minimal_protocol_write_args_to_buffer"
RESPONSE: Final = "wasm_minimal_protocol_send_result_to_host"
SEED: Final = bytes(16)
MEMORY: Final = 512 * 1024 * 1024


def reject(message: str) -> Never:
    raise wasmtime.Trap(message)


def require(
    function: wasmtime.FuncType,
    *,
    parameters: int,
    results: int,
) -> None:
    word = wasmtime.ValType.i32()
    if (
        len(function.params) != parameters
        or len(function.results) != results
        or any(found != word for found in (*function.params, *function.results))
    ):
        reject("invalid guest function signature")


def _started(
    store: wasmtime.Store,
    *,
    initialize: Callable[[wasmtime.Store], object],
    invoke: Callable[[wasmtime.Store, int], object],
    length: int,
) -> object:
    if initialize(store) is not None:
        reject("unexpected initialization result")
    return invoke(store, length)


def memory(caller: wasmtime.Caller) -> wasmtime.Memory:
    match caller.get("memory"):
        case wasmtime.Memory() as found:
            return found
        case _:
            reject("the guest must export its memory")


@final
@stateful
class _Channel:
    source: BytesIO
    output: BytesIO
    seed: BytesIO

    def receive(self, caller: wasmtime.Caller, pointer: int) -> None:
        data = self.source.read()
        if not data or pointer < 0:
            reject("invalid input request")
        _ = memory(caller).write(caller, data, pointer)

    def send(self, caller: wasmtime.Caller, *region: int) -> None:
        pointer, size = region
        if (
            self.source.tell() == 0
            or self.output.tell()
            or pointer < 0
            or size <= 0
        ):
            reject("invalid result")
        end = pointer + size
        data = memory(caller).read(caller, pointer, end)
        if len(data) != size:
            reject("truncated result")
        _ = self.output.write(data)

    def hash_seed(
        self,
        caller: wasmtime.Caller,
        *region: int,
    ) -> int:
        pointer, size = region
        if pointer < 0 or size != len(SEED) or self.seed.tell():
            reject("only one fixed hash seed is available")
        _ = memory(caller).write(caller, self.seed.read(), pointer)
        return 0

    def connect(
        self,
        linker: wasmtime.Linker,
        *,
        code: wasmtime.Module,
    ) -> None:
        for imported in code.imports:
            match imported.module, imported.name, imported.type:
                case "typst_env", name, wasmtime.FuncType() as signature if (
                    name == REQUEST
                ):
                    require(signature, parameters=1, results=0)
                    linker.define_func(
                        PROTOCOL,
                        REQUEST,
                        signature,
                        self.receive,
                        access_caller=True,
                    )
                case "typst_env", name, wasmtime.FuncType() as signature if (
                    name == RESPONSE
                ):
                    require(signature, parameters=2, results=0)
                    linker.define_func(
                        PROTOCOL,
                        RESPONSE,
                        signature,
                        self.send,
                        access_caller=True,
                    )
                case (
                    "wasi_snapshot_preview1",
                    "random_get",
                    wasmtime.FuncType() as signature,
                ):
                    require(signature, parameters=2, results=1)
                    linker.define_func(
                        imported.module,
                        "random_get",
                        signature,
                        self.hash_seed,
                        access_caller=True,
                    )
                case _:
                    pass
        linker.define_unknown_imports_as_traps(code)


@final
@stateful
class Module:
    engine: wasmtime.Engine
    code: wasmtime.Module

    def _invoke(
        self,
        function: str,
        *,
        channel: _Channel,
        length: int,
    ) -> object:
        store = wasmtime.Store(self.engine)
        linker = wasmtime.Linker(self.engine)
        with store, linker:
            store.set_limits(
                memory_size=MEMORY, instances=1, memories=1, tables=1
            )
            channel.connect(linker, code=self.code)
            instance = linker.instantiate(store, self.code)
            exports = instance.exports(store)
            match exports.get("_initialize"), exports.get(function):
                case wasmtime.Func() as initialize, wasmtime.Func() as invoke:
                    require(initialize.type(store), parameters=0, results=0)
                    require(invoke.type(store), parameters=1, results=1)
                    return _started(
                        store,
                        initialize=initialize,
                        invoke=invoke,
                        length=length,
                    )
                case _:
                    reject("missing guest entry point")

    @catching(
        wasmtime.Trap,
        wasmtime.WasmtimeError,
        IndexError,
        ValueError,
        OverflowError,
    )
    def evaluate(
        self,
        function: str,
        *,
        argument: bytes,
    ) -> bytes:
        channel = _Channel(
            source=BytesIO(argument),
            output=BytesIO(),
            seed=BytesIO(SEED),
        )
        status = self._invoke(function, channel=channel, length=len(argument))
        if (
            type(status) is not int
            or status != 0
            or channel.source.read()
            or not channel.output.tell()
        ):
            reject("incomplete guest response")
        return channel.output.getvalue()


@lru_cache(maxsize=1)
@catching(wasmtime.WasmtimeError)
def compiled(program: bytes, *, _runtime: Digest) -> Module:
    config = wasmtime.Config()
    config.wasm_threads = False
    config.wasm_relaxed_simd = False
    config.wasm_simd = False
    config.cranelift_nan_canonicalization = True
    engine = wasmtime.Engine(config)
    code = wasmtime.Module(engine, program)
    return Module(engine=engine, code=code)
