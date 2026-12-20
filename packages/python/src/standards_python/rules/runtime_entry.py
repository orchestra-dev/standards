from ast import Attribute, Call, Constant, Import, ImportFrom, keyword
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import MCP_RUNTIME_ENTRY
from standards_python.rules.data_index import declarations
from standards_python.rules.declared_types import value_type
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding
from standards_python.rules.vendor_literals import (
    MCP_SERVERS,
    SERVER_INSTANCE,
    calls,
    receiver,
)
lazy from standards_python.rules.data_index import Bindings

STARTUP: Final = Guided(
    note=(
        "start std once with `serve(server) > run` at application startup."
        " Decorate `async def serve(server: MCPServer) -> Ok[int]` with `@effect`."
        " In its body,"
        " use `await server.run_stdio_async()` and `return Ok(0)`."
        " Await the work in handlers. Bind request capabilities for one request"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({MCP_RUNTIME_ENTRY: STARTUP})


def stdio(call: Call) -> bool:
    match call:
        case (
            Call(args=[], keywords=[])
            | Call(args=[Constant(value="stdio")], keywords=[])
            | Call(
                args=[],
                keywords=[
                    keyword(arg="transport", value=Constant(value="stdio"))
                ],
            )
        ):
            return True
        case _:
            return False


def server(node: expr, *, bindings: Bindings, kinds: SymbolKinds) -> bool:
    return receiver(node, bindings=bindings) == SERVER_INSTANCE or (
        (declared := value_type(node, kinds=kinds)) is not None
        and qualified(declared.symbol(kinds=kinds)) in MCP_SERVERS
    )


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    if not any(
        name == "std" or name.startswith("std.")
        for statement in tree.body
        if isinstance(statement, Import | ImportFrom)
        for _, name in declarations(statement)
    ):
        return
    for call, bindings in calls(tree):
        match call.func:
            case Attribute(value=owner, attr="run") if stdio(call) and server(
                owner, bindings=bindings, kinds=kinds
            ):
                yield guided_finding(
                    call,
                    rule=MCP_RUNTIME_ENTRY,
                    message="`MCPServer.run` starts its own event loop for stdio",
                    guide=STARTUP,
                )
            case _:
                pass
