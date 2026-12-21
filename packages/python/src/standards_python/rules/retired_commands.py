from ast import Call
from typing import Final
lazy from ast import AST, Module
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules import command_io, direct_io, std_api
from standards_python.rules.catalog import LOGGED_COMMAND
from standards_python.rules.data_index import reference
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        f"{command_io.LOGGED} Preserve cwd, env, group ownership and the deadline."
        " A relative log opens in the parent's working directory. Opening or"
        " launching can fail with OSError. Success carries Finished with both"
        " text fields empty. Omit checked to keep every exit status as data"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({LOGGED_COMMAND: GUIDE})


def judge(node: AST, scope: direct_io.Scope) -> Iterator[Finding]:
    match node:
        case Call(func=callee) if (
            reference(callee, bindings=scope.bindings) == std_api.COMMAND_LOGGED
        ):
            yield guided_finding(
                node,
                rule=LOGGED_COMMAND,
                message="This std pin has retired command_logged",
                guide=GUIDE,
            )
        case _:
            return


def findings(tree: Module) -> Iterator[Finding]:
    return direct_io.scan(
        tree,
        scope=direct_io.Scope(
            bindings=FrozenOrderedDict(), names=FrozenList(), judge=judge
        ),
    )
