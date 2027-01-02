from ast import Attribute, ImportFrom, Load
from typing import Final
lazy from ast import AST
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from checks.base.items import item_at
from std.collections import FrozenOrderedDict
from std.record import amend, to

from standards_python.rules.catalog import THREAD_DISPATCH
from standards_python.rules.data_index import reference
from standards_python.rules.source import guided_finding
lazy from standards_python.rules.direct_io import Scope
lazy from standards_python.rules.source import Finding

ADAPTER: Final = Guided(
    note=(
        "compose a public std effect with `>>`. For example, use"
        " `path >> read >> text` from `std.files` to read text."
        " Keep blocking SDK calls behind one named shell adapter"
    ),
    topic=Topic.FUNCTIONS,
)
SUPPORTED: Final = amend(
    ADAPTER,
    to(
        Guided,
        note=(
            f"{ADAPTER.note}. When std provides `blocking.call`, return"
            " `blocking.call(partial(worktree, folder))` from that adapter."
            " Import `blocking` from `std` and `partial` from `functools`."
            " Put the SDK operation inside the zero-argument synchronous callable."
            " Ok and Err pass through. Set `catching=OSError` or a tuple for expected"
            " exceptions. Other exceptions propagate. Attach cleanup to the acquisition."
            " Interruption waits for the active call before cleanup"
        ),
    ),
)
GUIDANCE: Final = FrozenOrderedDict.of({THREAD_DISPATCH: SUPPORTED})


def judge(node: AST, scope: Scope, *, guide: Guided) -> Iterator[Finding]:
    match node:
        case ImportFrom(module="asyncio" | "asyncio.threads", level=0) if any(
            alias.name == "to_thread" for alias in node.names
        ):
            pass
        case Attribute(attr="to_thread", ctx=Load()) if reference(
            node, bindings=scope.bindings
        ) in {"asyncio.to_thread", "asyncio.threads.to_thread"}:
            pass
        case _:
            return
    yield amend(
        guided_finding(
            node,
            rule=THREAD_DISPATCH,
            message="`asyncio.to_thread` bypasses std effect scheduling",
            guide=guide,
        ),
        to(
            Finding,
            item=item_at(scope.names),
        ),
    )
