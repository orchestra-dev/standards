from typing import Final
lazy from collections.abc import Iterator

import pytest
import wasmtime
from librarian.core.digests import content_digest
from standards_testkit.helpers import ok
from std.collections import FrozenList
from std.result import Err, Ok

from checks.runtime import wasm

READ: Final = "(call $request (i32.const 0))"
SEND: Final = "(call $send (i32.const 0) (i32.const 2))"
SEED: Final = "(drop (call $seed (i32.const 16) (i32.const 16)))"


def program(
    body: str,
    *,
    imports: str = "",
    result: str = "i32",
) -> wasm.Module:
    text = f"""(module
        (import "typst_env" "{wasm.REQUEST}" (func $request (param i32)))
        (import "typst_env" "{wasm.RESPONSE}" (func $send (param i32 i32)))
        (import "wasi_snapshot_preview1" "random_get"
            (func $seed (param i32 i32) (result i32)))
        {imports}
        (memory (export "memory") 1)
        (func (export "_initialize"))
        (func (export "scan") (param i32) (result {result})
            {body}))"""
    raw = bytes(wasmtime.wat2wasm(text))
    identity = content_digest(raw)
    return ok(wasm.compiled(raw, _runtime=identity))


def test_only_the_current_request_enters_a_new_instance() -> None:
    module = program(f"""
        (if (i32.load8_u (i32.const 9)) (then unreachable))
        (i32.store8 (i32.const 9) (i32.const 1))
        {READ} {SEND} (i32.const 0)
    """)
    for argument in (b"b", b"c", b"b"):
        assert module.evaluate("scan", argument=b"a" + argument) == Ok(
            b"a" + argument
        )


def test_one_fixed_seed_is_the_only_random_input() -> None:
    module = program(f"""
        {READ}
        (i64.store (i32.const 16) (i64.const -1))
        {SEED}
        (call $send (i32.const 16) (i32.const 16))
        (i32.const 0)
    """)
    assert module.evaluate("scan", argument=b"ab") == Ok(bytes(16))


@pytest.mark.parametrize(
    "service",
    FrozenList((
        "clock_time_get",
        "fd_read",
        "path_open",
        "environ_get",
        "sock_recv",
        "proc_exit",
        "unknown",
    )),
)
def test_ambient_services_trap_even_when_the_guest_could_send_a_result(
    service: str,
) -> None:
    module = program(
        f"{READ} {SEND} (call $host) (i32.const 0)",
        imports=f'(import "wasi_snapshot_preview1" "{service}" (func $host))',
    )
    assert isinstance(module.evaluate("scan", argument=b"ab"), Err)


def invalid() -> Iterator[str]:
    yield SEND
    yield READ
    yield f"{READ} {READ} {SEND}"
    yield f"{READ} {SEND} {SEND}"
    yield f"{READ} {SEED} {SEED} {SEND}"
    yield f"{READ} (drop (call $seed (i32.const 0) (i32.const 4))) {SEND}"
    yield f"{READ} (call $send (i32.const 65535) (i32.const 2))"
    yield f"{READ} (call $send (i32.const -1) (i32.const 1))"
    yield f"{READ} (call $send (i32.const 0) (i32.const 0))"
    yield f"(call $request (i32.const 65535)) {SEND}"
    yield f"{READ} {SEND} unreachable"


INVALID: Final = FrozenList(invalid())


@pytest.mark.parametrize("body", INVALID)
def test_a_partial_or_ambiguous_response_never_succeeds(body: str) -> None:
    module = program(f"{body} (i32.const 0)")
    assert isinstance(module.evaluate("scan", argument=b"ab"), Err)


def test_requires_the_exact_export_and_success_status() -> None:
    for module in (
        program(f"{READ} {SEND} (i32.const 1)"),
        program(f"{READ} {SEND} (f32.const 0)", result="f32"),
    ):
        assert isinstance(module.evaluate("scan", argument=b"ab"), Err)
        assert isinstance(module.evaluate("absent", argument=b"ab"), Err)


def test_threads_and_shared_memory_are_disabled() -> None:
    raw = bytes(wasmtime.wat2wasm("(module (memory 1 1 shared))"))
    identity = content_digest(raw)
    assert isinstance(wasm.compiled(raw, _runtime=identity), Err)
