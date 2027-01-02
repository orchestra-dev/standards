from ast import (
    Assign,
    Attribute,
    Call,
    Constant,
    ExceptHandler,
    Expr,
    For,
    Name,
    Raise,
    Return,
    Try,
    With,
    keyword,
    walk,
    withitem,
)
from itertools import pairwise
from typing import Final, final
lazy from ast import Module, expr, stmt
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenList, FrozenOrderedDict
from std.record import stateful
lazy from std.collections import OrderedMapping

from standards_python.rules.data_index import reference, suites
lazy from standards_python.rules.data_index import Bindings

COMMAND: Final = (
    "use `std.command.command` for text on success and `CommandFailed` on nonzero exit,"
    " `std.command.executed` for bytes and exit status, or `std.command.command_status`"
    " for inherited output and a status. Use `command_lines` to stream stdout."
    " Build the words with `argv = Argv.of(program, *arguments)` and pipe them in,"
    " as in `argv >> command`. To pass settings, use `argv >> executed(cwd=root) >> checked`"
)
ROUTES: Final = (
    "When your std pin supports stream routes, use `argv >> executed(stdin=payload,"
    " stderr=MERGED) >> judge` for merged capture. Omitted stdin gives EOF."
    " Use `stdin=INHERIT` to read the parent's input. Both outputs default to capture."
    " Use `stdout=PARENT_STDERR, stderr=INHERIT` to keep parent stdout clean,"
    " or `DISCARD` for a silent stream. Redirected streams return empty bytes."
)
FILE: Final = (
    'For a shared append log use `stdout=ToFile(path=log, mode="append"), stderr=MERGED`.'
    " A file route opens before launch and defaults to truncation."
    " Capture first for atomic publication or to keep the old file on launch failure."
)
STATUS: Final = (
    "Use `std.command.executed` when nonzero status is data. A named step can"
    " read the status and bytes on `Exited` and apply the caller's decoding"
    " and failure policy. Launch and file errors return `OSError`."
)
LOGGED: Final = (
    'when std provides `checked`, set `output = ToFile(path=log, mode="append")`'
    " and compose `argv >> executed(stdout=output, stderr=MERGED, stops=Stops.GROUP) >> checked`"
    " for CommandFailed on nonzero exit. Apply `.limited(seconds=seconds)` to the composed effect."
)
GROUP: Final = (
    "When your std pin supports POSIX process groups, return"
    " `(argv >> executed(stops=Stops.GROUP)).limited(seconds=seconds)` for a foreground"
    " command. A deadline yields `TimedOut`. Cancellation sends SIGKILL to the"
    " owned group and reaps the direct child. Descendants that leave the group"
    f" may survive. For a shared log, {LOGGED}"
    " For `command_lines`, limit the consuming effect"
)
GUIDANCE: Final = f"{COMMAND}. {STATUS} {ROUTES} {FILE}"
type Options = OrderedMapping[str, expr]


@final
@stateful
class Alarm:
    start: Call
    block: Try


type Sites = OrderedMapping[Call, With | Alarm]


def invocation(node: stmt) -> Call | None:
    match node:
        case (
            Expr(value=Call() as call)
            | Assign(value=Call() as call)
            | Return(value=Call() as call)
        ):
            return call
        case _:
            return None


def enclosing(node: With) -> Iterator[tuple[Call, With]]:
    match node:
        case With(
            items=[
                withitem(context_expr=Call() as opening, optional_vars=Name())
            ],
            body=[first, *_],
        ):
            yield opening, node
            if command := invocation(first):
                yield command, node
        case _:
            return


def alarm(first: stmt, second: stmt) -> Iterator[tuple[Call, Alarm]]:
    match first, second:
        case Expr(value=Call() as start), (
            Try(body=[step], handlers=[], finalbody=[_, _]) as block
        ):
            if command := invocation(step):
                yield command, Alarm(start=start, block=block)
        case _:
            return


def contexts(tree: Module) -> Iterator[tuple[Call, With | Alarm]]:
    for node in walk(tree):
        match node:
            case With():
                yield from enclosing(node)
            case _:
                pass
        for body in suites(node):
            for first, second in pairwise(body):
                yield from alarm(first, second)


def sites(tree: Module) -> Sites:
    return FrozenOrderedDict.of_pairs(contexts(tree))


def kills_descendants(node: stmt, *, bindings: Bindings) -> bool:
    match node:
        case For(
            target=Name(id=name),
            iter=Call(
                func=Attribute(
                    value=Call(func=process, args=[], keywords=[]),
                    attr="children",
                ),
                keywords=[keyword(arg="recursive", value=Constant(value=True))],
            ),
            body=[
                Expr(
                    value=Call(
                        func=Attribute(value=Name(id=child), attr="kill"),
                        args=[],
                        keywords=[],
                    )
                )
            ],
            orelse=[],
        ):
            return (
                name == child
                and reference(process, bindings=bindings) == "psutil.Process"
            )
        case _:
            return False


def armed(start: Call) -> bool:
    match start.args:
        case [Constant(value=0)]:
            return False
        case [_]:
            return True
        case _:
            return False


def timed_out(site: Alarm, *, bindings: Bindings) -> bool:
    match site.block.finalbody:
        case [Expr(value=Call(func=stop, args=[Constant(value=0)])), cleanup]:
            return (
                armed(site.start)
                and reference(site.start.func, bindings=bindings)
                == reference(stop, bindings=bindings)
                == "signal.alarm"
                and kills_descendants(cleanup, bindings=bindings)
            )
        case _:
            return False


def reraised(tail: Iterable[stmt]) -> bool:
    match FrozenList.of(tail):
        case () | (Raise(exc=None, cause=None),):
            return True
        case _:
            return False


def killed(handler: ExceptHandler, *, child: str, bindings: Bindings) -> bool:
    match handler.body:
        case [
            Expr(
                value=Call(
                    func=signal,
                    args=[Attribute(value=Name(id=owner), attr="pid"), how],
                )
            ),
            Expr(
                value=Call(
                    func=Attribute(value=Name(id=waited), attr="wait"),
                    args=[],
                    keywords=[],
                )
            ),
            *tail,
        ]:
            return (
                owner == waited == child
                and reraised(tail)
                and reference(handler.type, bindings=bindings)
                == "subprocess.TimeoutExpired"
                and reference(signal, bindings=bindings) == "os.killpg"
                and reference(how, bindings=bindings) == "signal.SIGKILL"
            )
        case _:
            return False


def bounded(site: With, *, bindings: Bindings) -> bool:
    match site:
        case With(
            items=[withitem(optional_vars=Name(id=child))],
            body=[
                Try(body=[step], handlers=[handler], finalbody=[], orelse=[])
            ],
        ):
            pass
        case _:
            return False
    match invocation(step):
        case Call(
            func=Attribute(value=Name(id=target), attr="communicate"),
            keywords=options,
        ):
            return (
                target == child
                and any(
                    option.arg == "timeout" and not omitted(option.value)
                    for option in options
                )
                and killed(handler, child=child, bindings=bindings)
            )
        case _:
            return False


def temporary(node: Call, *, bindings: Bindings) -> bool:
    name = reference(node.func, bindings=bindings)
    if name == "tempfile.NamedTemporaryFile":
        return not node.args and all(
            option.arg is not None
            and (
                option.arg not in {"delete", "delete_on_close"}
                or enabled(option.value)
            )
            for option in node.keywords
        )
    return name in {"tempfile.TemporaryFile", "tempfile.SpooledTemporaryFile"}


def captured(site: With, *, output: expr | None, bindings: Bindings) -> bool:
    match site, output:
        case (
            With(
                items=[
                    withitem(
                        context_expr=Call() as opening,
                        optional_vars=Name(id=handle),
                    )
                ],
                body=[
                    _,
                    Expr(
                        value=Call(
                            func=Attribute(value=Name(id=seek), attr="seek"),
                            args=[Constant(value=0)],
                        )
                    ),
                    read,
                ],
            ),
            Name(id=name),
        ) if handle == seek == name:
            pass
        case _:
            return False
    match invocation(read):
        case Call(
            func=Attribute(value=Name(id=reader), attr="read"),
            args=[],
            keywords=[],
        ):
            return reader == name and temporary(opening, bindings=bindings)
        case _:
            return False


def omitted(node: expr) -> bool:
    return isinstance(node, Constant) and node.value is None


def enabled(node: expr | None) -> bool:
    return isinstance(node, Constant) and node.value is True


def merged(
    options: Options,
    *,
    bindings: Bindings,
    site: With | Alarm | None,
) -> str:
    output = options.get("stdout")
    match site:
        case With() if captured(site, output=output, bindings=bindings):
            return "Use `stderr=MERGED` to capture both streams without a temporary file."
        case _:
            pass
    if reference(output, bindings=bindings) == "subprocess.PIPE":
        return (
            "Use `argv >> executed(stdin=payload, stderr=MERGED) >> judge` for the supplied input."
            if "input" in options
            else "Use `stderr=MERGED` to collect both streams in stdout."
        )
    match output:
        case None | Constant(value=None):
            return "Use `stdout=INHERIT, stderr=MERGED` to send both streams to the parent's output."
        case _ if reference(output, bindings=bindings) == "sys.stderr":
            return "Use `stdout=PARENT_STDERR, stderr=MERGED` to send both streams to the parent's stderr."
        case _ if reference(output, bindings=bindings) == "subprocess.DEVNULL":
            return (
                "Use `stdout=DISCARD, stderr=MERGED` to silence both streams."
            )
        case _:
            return FILE


def streams(
    options: Options,
    *,
    bindings: Bindings,
    site: With | Alarm | None,
) -> str:
    errors = reference(options.get("stderr"), bindings=bindings)
    output = reference(options.get("stdout"), bindings=bindings)
    if errors == "subprocess.STDOUT":
        return merged(options, bindings=bindings, site=site)
    if "subprocess.DEVNULL" in {output, errors}:
        return "Use `DISCARD` for each silent stream."
    if output == "sys.stderr":
        match options.get("stderr"):
            case None | Constant(value=None):
                return "For parent diagnostics use `stdout=PARENT_STDERR, stderr=INHERIT`."
            case _:
                return "Use `stdout=PARENT_STDERR` and keep the separate stderr destination."
    if enabled(options.get("capture_output")):
        return "Keep both outputs captured."
    return "Use `INHERIT` for each output that should reach the parent."


def routes(
    options: Options,
    *,
    bindings: Bindings,
    site: With | Alarm | None,
) -> str:
    sink = streams(options, bindings=bindings, site=site)
    return (
        f"{STATUS} When your std pin supports stream routes, preserve each destination. {sink}"
        " Both outputs default to capture. A redirected stream returns empty bytes."
        " Omitted stdin gives EOF. Use `stdin=INHERIT` for the parent's input."
        " For inherited output and a status use `command_status`"
    )


def recommendation(
    call: Call,
    *,
    api: str,
    bindings: Bindings,
    site: With | Alarm | None,
) -> str:
    options = FrozenOrderedDict.of_pairs(
        (arg.arg, arg.value) for arg in call.keywords if arg.arg is not None
    )
    match api, site:
        case "subprocess.Popen", With() if enabled(
            options.get("start_new_session")
        ) and bounded(site, bindings=bindings):
            return GROUP
        case "subprocess.run", Alarm() if timed_out(site, bindings=bindings):
            return f"{GROUP}. Review which descendants belong to the command before replacing the alarm"
        case "subprocess.run", _ if options:
            pass
        case _:
            return COMMAND
    if enabled(options.get("check")):
        return f"{COMMAND}. Preserve the caller's encoding. Keep explicit status checks on routed bytes"
    return routes(options, bindings=bindings, site=site)
