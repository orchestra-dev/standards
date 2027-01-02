from ast import (
    AnnAssign,
    Assign,
    Attribute,
    BinOp,
    Call,
    Compare,
    FunctionDef,
    Gt,
    If,
    Load,
    Name,
    NamedExpr,
    Return,
    RShift,
    Yield,
    YieldFrom,
    expr,
    walk,
)
from typing import Final, final
lazy from ast import Module, stmt
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenList, FrozenOrderedDict
from std.record import amend, stateful, to
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import DEPENDENT_COMMANDS
from standards_python.rules.data_index import lexical_nodes
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, dotted, guided_finding

GUIDE: Final = Guided(
    note=(
        "compose dependent commands with `resolve >> command >> arguments >> command > run`."
        " The next command starts only on success. Keep independent checks,"
        " recovery and cleanup explicit. Review the builder's thread and service lifetime"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({DEPENDENT_COMMANDS: GUIDE})


@final
@stateful
class Launch:
    command: str
    argument: expr
    terminal: str


def launch(node: expr, *, kinds: SymbolKinds) -> Launch | None:
    match node:
        case (
            Compare(left=BinOp() as work, ops=[Gt()], comparators=[runner])
            | Call(func=runner, args=[BinOp() as work], keywords=[])
        ):
            pass
        case _:
            return None
    match work:
        case BinOp(left=argument, op=RShift(), right=command) if (
            (step := dotted(command))
            and (terminal := dotted(runner))
            and qualified(kinds.resolve(command)) == "std.command.command"
            and qualified(kinds.resolve(runner)) == "std.runtime.run"
        ):
            return Launch(command=step, argument=argument, terminal=terminal)
        case _:
            return None


def passes_failure(node: stmt, *, name: str, kinds: SymbolKinds) -> bool:
    match node:
        case If(
            test=Call(func=test, args=[Name(id=checked), error], keywords=[]),
            body=[Return(value=Name(id=returned))],
            orelse=[],
        ):
            return (
                name == checked == returned
                and qualified(kinds.resolve(test)) == "builtins.isinstance"
                and qualified(kinds.resolve(error)) == "std.result.Err"
            )
        case _:
            return False


def uses_success(function: FunctionDef) -> bool:
    match function.body, (*function.args.posonlyargs, *function.args.args):
        case [Return() as result], (argument,):
            nodes = FrozenList.of(lexical_nodes(result))
            return not any(
                isinstance(node, (Yield, YieldFrom, NamedExpr))
                for node in nodes
            ) and any(
                isinstance(node, Name)
                and isinstance(node.ctx, Load)
                and node.id == argument.arg
                for node in nodes
            )
        case _:
            return False


def arguments(node: expr, *, name: str, kinds: SymbolKinds) -> str | None:
    match node:
        case Call(
            func=builder,
            args=[Attribute(value=Name(id=source), attr="value")],
            keywords=[],
        ) if source == name:
            pass
        case _:
            return None
    if (fact := kinds.resolve(builder)) is None:
        return None
    match kinds.definition(fact):
        case Defined(node=FunctionDef(decorator_list=[]) as function) if (
            uses_success(function)
        ):
            return dotted(builder)
        case _:
            return None


def composition(node: FunctionDef, *, kinds: SymbolKinds) -> str | None:
    match node.body:
        case [
            Assign(targets=[Name(id=name)], value=start)
            | AnnAssign(target=Name(id=name), value=expr() as start),
            guard,
            Return(value=expr() as end),
        ] if passes_failure(guard, name=name, kinds=kinds):
            pass
        case _:
            return None
    match launch(start, kinds=kinds), launch(end, kinds=kinds):
        case Launch() as first, Launch() as second:
            pass
        case _:
            return None
    source = dotted(first.argument)
    build = arguments(second.argument, name=name, kinds=kinds)
    if not source or not build:
        return None
    return f"{source} >> {first.command} >> {build} >> {second.command} > {second.terminal}"


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case FunctionDef() if expression := composition(node, kinds=kinds):
                yield guided_finding(
                    node,
                    rule=DEPENDENT_COMMANDS,
                    message="the second command uses the first command's success and restarts std",
                    guide=amend(
                        GUIDE,
                        to(
                            Guided,
                            note=f"compose the commands with `{expression}`. Keep the same failure and review the builder's thread and service lifetime",
                        ),
                    ),
                )
            case _:
                pass
