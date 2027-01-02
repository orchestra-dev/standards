from ast import (
    Attribute,
    BinOp,
    Call,
    Constant,
    Dict,
    FormattedValue,
    FunctionDef,
    GeneratorExp,
    JoinedStr,
    List,
    ListComp,
    Name,
    Return,
    Starred,
    Sub,
    Tuple,
    expr,
    walk,
)
from typing import Final, final
lazy from ast import Module
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import PurePath

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import LOGGED_MEASUREMENTS, NO_REPORT_TABLES
from standards_python.rules.declared_types import value_type
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "record elapsed work in a span with `Effect.traced` and counts as"
        " OpenTelemetry metrics. Use Tuner to report them"
    ),
    topic=Topic.FUNCTIONS,
)
LOGGED: Final = Guided(
    note=(
        "keep application messages in the logger. Record measured work with"
        " `Effect.traced` and send aggregate counts as OpenTelemetry metrics"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    NO_REPORT_TABLES: GUIDE,
    LOGGED_MEASUREMENTS: LOGGED,
})
LEVELS: Final = FrozenOrderedSet(
    "log",
    "debug",
    "info",
    "warning",
    "warn",
    "error",
    "exception",
    "critical",
    "fatal",
)
LOGGERS: Final = FrozenOrderedSet("logging.Logger", "logging.LoggerAdapter")
ROOT_LOGS: Final = FrozenOrderedSet.of(f"logging.{method}" for method in LEVELS)

CONSOLE: Final = FrozenOrderedSet("sys.stdout", "sys.stderr")
MIN_COLUMNS: Final = 2
NO_VALUES: Final = FrozenOrderedSet[expr]()
CLOCKS: Final = FrozenOrderedSet(
    "time.monotonic",
    "time.monotonic_ns",
    "time.perf_counter",
    "time.perf_counter_ns",
    "time.process_time",
    "time.process_time_ns",
    "time.time",
    "time.time_ns",
    "datetime.datetime.now",
)
FORMATTING: Final = FrozenOrderedSet(
    "builtins.str",
    "builtins.format",
    "builtins.round",
    "builtins.tuple",
    "builtins.list",
)
ITEMS: Final = "std.collections.FrozenList"


def console(call: Call, *, kinds: SymbolKinds) -> bool:
    match call.func:
        case Attribute(value=owner, attr="write"):
            return qualified(kinds.resolve(owner)) in CONSOLE
        case Name() | Attribute(attr="print"):
            if qualified(kinds.resolve(call.func)) != "builtins.print":
                return False
        case _:
            return False
    for option in call.keywords:
        match option.arg, option.value:
            case None, _:
                return False
            case "file", Constant(value=None):
                pass
            case "file", target if (
                qualified(kinds.resolve(target)) not in CONSOLE
            ):
                return False
            case _:
                pass
    return True


def separator(node: expr) -> bool:
    match node:
        case Constant(value=str() as text):
            return text.strip(" ") in {"|", "\t"}
        case _:
            return False


def aligned(node: expr) -> bool:
    match node:
        case FormattedValue(
            format_spec=JoinedStr(values=[Constant(value=str() as spec)])
        ):
            return spec.lstrip("<>^")[:1].isdigit()
        case _:
            return False


def literal(node: expr) -> str:
    match node:
        case Constant(value=str() as text):
            return text
        case _:
            return ""


def columns(node: expr) -> bool:
    match node:
        case JoinedStr(values=[*parts, last]):
            text = "".join(map(literal, parts)) + literal(last).rstrip("\n")
            return "\n" not in text and (
                " | " in text
                or "\t" in text
                or sum(map(aligned, (*parts, last))) >= MIN_COLUMNS
            )
        case Call(func=Attribute(value=delimiter, attr="join")):
            return separator(delimiter)
        case GeneratorExp(elt=Call() as row) | ListComp(elt=Call() as row):
            return columns(row)
        case _:
            return False


def pieces(node: expr) -> Iterator[expr]:
    match node:
        case Tuple(elts=elements) | List(elts=elements):
            yield from elements
        case JoinedStr(values=parts):
            yield from (
                part.value for part in parts if isinstance(part, FormattedValue)
            )
        case Starred(value=value):
            yield value
        case BinOp(left=left, right=right):
            yield left
            yield right
        case (
            GeneratorExp(elt=item, generators=loops)
            | ListComp(elt=item, generators=loops)
        ):
            yield item
            names = FrozenOrderedSet.of(
                child.id for child in walk(item) if isinstance(child, Name)
            )
            yield from (
                loop.iter
                for loop in loops
                if isinstance(loop.target, Name) and loop.target.id in names
            )
        case Call(
            func=Attribute(value=Constant(value=str()), attr="join"),
            args=[rows],
        ):
            yield rows
        case Call(
            func=Attribute(
                value=value, attr="total_seconds" | "rjust" | "ljust"
            )
        ):
            yield value
        case _:
            pass


@final
@stateful
class Rendering:
    kinds: SymbolKinds
    path: PurePath

    def local(self, node: expr) -> Defined | None:
        fact = self.kinds.resolve(node)
        if fact is not None and fact.file == self.path:
            return self.kinds.definition(fact)
        return None

    def logger(self, node: expr) -> bool:
        origin = self.called(node)
        return (
            origin == "logging.getLogger"
            or origin in LOGGERS
            or (
                (declared := value_type(node, kinds=self.kinds)) is not None
                and qualified(declared.symbol(kinds=self.kinds)) in LOGGERS
            )
        )

    def logged(self, call: Call) -> bool:
        match call.func:
            case Attribute(value=receiver, attr=label) if label in LEVELS:
                return qualified(
                    self.kinds.resolve(call.func)
                ) in ROOT_LOGS or self.logger(receiver)
            case Name():
                return qualified(self.kinds.resolve(call.func)) in ROOT_LOGS
            case _:
                return False

    def listed(self, call: Call) -> bool:
        return qualified(self.kinds.resolve(call.func)) == ITEMS

    def formatting(self, call: Call) -> bool:
        match call.func:
            case Attribute(value=owner, attr="of"):
                return qualified(self.kinds.resolve(owner)) == ITEMS
            case _:
                return qualified(self.kinds.resolve(call.func)) in FORMATTING

    def inputs(self, node: expr) -> Iterator[expr]:
        match node:
            case Name():
                match self.local(node):
                    case Defined(value=expr() as value):
                        yield value
                    case _:
                        pass
            case Call(func=Name() | Attribute()):
                if self.listed(node):
                    yield from node.args
                elif self.formatting(node):
                    yield from node.args[:1]
                else:
                    match self.local(node.func):
                        case Defined(
                            node=FunctionDef(
                                body=[*_, Return(value=expr() as result)]
                            )
                        ):
                            yield result
                        case _:
                            yield from pieces(node)
            case _:
                yield from pieces(node)

    def values(
        self,
        nodes: Iterable[expr],
        *,
        seen: OrderedSet[expr] = NO_VALUES,
    ) -> Iterator[expr]:
        if not (current := FrozenOrderedSet.of(nodes) - seen):
            return
        yield from current
        yield from self.values(
            (part for node in current for part in self.inputs(node)),
            seen=seen | current,
        )

    def called(self, node: expr) -> str:
        match node:
            case Call(func=callee):
                return qualified(self.kinds.resolve(callee))
            case Name():
                match self.local(node):
                    case Defined(value=Call(func=callee)):
                        return qualified(self.kinds.resolve(callee))
                    case _:
                        return ""
            case _:
                return ""

    def measured(self, node: expr) -> bool:
        match node:
            case BinOp(left=left, op=Sub(), right=right):
                clock = self.called(left)
                return clock in CLOCKS and clock == self.called(right)
            case Call(func=total, args=[GeneratorExp(elt=Call(func=size))]):
                return (
                    qualified(self.kinds.resolve(total)) == "builtins.sum"
                    and qualified(self.kinds.resolve(size)) == "builtins.len"
                )
            case _:
                return False

    def table(self, call: Call) -> bool:
        if (
            any(
                option.arg == "sep" and separator(option.value)
                for option in call.keywords
            )
            and len(call.args) >= MIN_COLUMNS
        ) or any(map(separator, call.args[1:-1])):
            return any(self.measured(value) for value in self.values(call.args))
        return any(
            columns(node)
            and any(self.measured(value) for value in self.values((node,)))
            for node in self.values(call.args)
        )


def logged_values(call: Call) -> Iterator[expr]:
    yield from call.args
    for option in call.keywords:
        match option.arg, option.value:
            case "extra", Dict(values=values):
                yield from values
            case "msg", message:
                yield message
            case _:
                pass


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    path: PurePath,
) -> Iterator[Finding]:
    rendering = Rendering(kinds=kinds, path=path)
    for node in (child for child in walk(tree) if isinstance(child, Call)):
        if console(node, kinds=kinds) and rendering.table(node):
            yield guided_finding(
                node,
                rule=NO_REPORT_TABLES,
                message="This console table reports measurements",
                guide=GUIDE,
            )
        elif rendering.logged(node) and any(
            rendering.measured(value)
            for value in rendering.values(logged_values(node))
        ):
            yield guided_finding(
                node,
                rule=LOGGED_MEASUREMENTS,
                message="This log entry reports a measured duration or aggregate count",
                guide=LOGGED,
            )
