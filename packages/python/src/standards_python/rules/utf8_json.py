from ast import (
    Attribute,
    Call,
    Constant,
    FormattedValue,
    FunctionDef,
    ImportFrom,
    JoinedStr,
    Match,
    MatchAs,
    MatchClass,
    Name,
    NamedExpr,
    Return,
    keyword,
    match_case,
    walk,
)
from typing import Final
lazy from ast import Module, alias, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import UTF8_JSON
from standards_python.rules.data_index import reference
from standards_python.rules.record_fields import qualified
from standards_python.rules.source import Finding, guided_finding, parameters
from standards_python.rules.vendor_literals import calls, resolved_nodes, scoped
lazy from standards_python.rules.data_index import Bindings

GUIDE: Final = Guided(
    note=(
        "use `decode(Utf8) >> decode(Json(Schema))` for UTF-8 bytes."
        " Check the command status first and keep raw stderr on failure."
        " For a synchronous result, bind `Utf8.parse(data)` then"
        " `Json(Schema).parse(text)`. Use only the JSON step for text"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({UTF8_JSON: GUIDE})
ENCODINGS: Final = FrozenOrderedSet("utf-8", "utf8", "utf_8")


def strict_encoding(call: Call) -> bool:
    match call.args, call.keywords:
        case [], []:
            return True
        case ([Constant(value=str() as name)], []) | (
            [],
            [keyword(arg="encoding", value=Constant(value=str() as name))],
        ):
            return name.lower() in ENCODINGS
        case _:
            return False


def command_stdout(call: Call) -> bool:
    match call:
        case Call(
            args=[
                Call(
                    func=Attribute(
                        value=Attribute(attr="stdout"), attr="decode"
                    )
                ) as conversion
            ],
            keywords=[],
        ):
            return strict_encoding(conversion)
        case _:
            return False


def imported_loaders(tree: Module) -> Iterator[alias]:
    for node in walk(tree):
        match node:
            case ImportFrom(module="json", level=0, names=names):
                yield from (item for item in names if item.name == "loads")
            case _:
                pass


def loader_sites(tree: Module) -> OrderedSet[tuple[int, int]]:
    direct = FrozenList.of(
        call.func
        for call, bindings in calls(tree)
        if command_stdout(call)
        and reference(call.func, bindings=bindings) == "json.loads"
    )
    names = FrozenOrderedSet.of(
        node.id for node in direct if isinstance(node, Name)
    )
    imports = (
        alias
        for alias in imported_loaders(tree)
        if (alias.asname or alias.name) in names
    )
    return FrozenOrderedSet.of(
        (node.lineno, node.col_offset) for node in (*direct, *imports)
    )


def strict_decode(subject: expr, *, kinds: SymbolKinds) -> str | None:
    match subject.value if isinstance(subject, NamedExpr) else subject:
        case (
            Call(
                func=Call(
                    func=Call(func=catch, args=[failure], keywords=[]),
                    args=[Attribute(value=Name(id=name), attr="decode")],
                    keywords=[],
                ),
            ) as call
        ) if (
            strict_encoding(call)
            and qualified(kinds.resolve(catch)) == "std.result.catching"
            and qualified(kinds.resolve(failure))
            == "builtins.UnicodeDecodeError"
        ):
            return name
        case _:
            return None


def typed_json(
    case: match_case,
    *,
    bindings: Bindings,
    kinds: SymbolKinds,
) -> bool:
    match case:
        case match_case(
            pattern=MatchClass(
                cls=ok, patterns=[MatchAs(name=text)], kwd_attrs=[]
            ),
            guard=None,
            body=[Return(value=Call(func=parse, args=args, keywords=[]))],
        ) if qualified(kinds.resolve(ok)) == "std.result.Ok":
            match parse, args:
                case Attribute(
                    value=Call(func=codec, args=[_], keywords=[]), attr="parse"
                ), [Name(id=name)]:
                    return (
                        name == text
                        and qualified(kinds.resolve(codec)) == "std.codec.Json"
                    )
                case _, [Name(id=name), _]:
                    return (
                        name == text
                        and reference(parse, bindings=bindings)
                        == "std.decode.decoded_json"
                    )
                case _:
                    return False
        case _:
            return False


def byte_offset(message: expr, *, error: str) -> bool:
    match message:
        case JoinedStr(
            values=[
                Constant(value="Invalid UTF-8 at byte "),
                FormattedValue(
                    value=Attribute(value=Name(id=source), attr="start"),
                    conversion=-1,
                    format_spec=None,
                ),
            ]
        ):
            return source == error
        case _:
            return False


def malformed(case: match_case, *, kinds: SymbolKinds) -> bool:
    match case:
        case match_case(
            pattern=MatchClass(
                cls=err, patterns=[MatchAs(name=str() as error)], kwd_attrs=[]
            ),
            guard=None,
            body=[
                Return(
                    value=Call(
                        func=wrap,
                        args=[
                            Call(
                                func=report,
                                args=[],
                                keywords=[
                                    keyword(arg="message", value=message)
                                ],
                            )
                        ],
                        keywords=[],
                    )
                )
            ],
        ):
            return (
                qualified(kinds.resolve(err))
                == qualified(kinds.resolve(wrap))
                == "std.result.Err"
                and qualified(kinds.resolve(report)) == "std.schema.Malformed"
                and byte_offset(message, error=error)
            )
        case _:
            return False


def adapter(
    node: FunctionDef,
    *,
    bindings: Bindings,
    kinds: SymbolKinds,
) -> bool:
    match node.body:
        case [Match(subject=subject, cases=[success, failure, *_])] if (
            source := strict_decode(subject, kinds=kinds)
        ):
            return (
                any(
                    param.arg == source
                    and param.annotation is not None
                    and qualified(kinds.resolve(param.annotation))
                    == "builtins.bytes"
                    for param in parameters(node.args)
                )
                and malformed(failure, kinds=kinds)
                and typed_json(
                    success, bindings=scoped(node, outer=bindings), kinds=kinds
                )
            )
        case _:
            return False


def findings(tree: Module, *, kinds: SymbolKinds) -> Iterator[Finding]:
    if not any(
        isinstance(node, Attribute) and node.attr == "decode"
        for node in walk(tree)
    ):
        return
    for node, bindings in resolved_nodes(tree, bindings=FrozenOrderedDict()):
        match node:
            case FunctionDef() if adapter(node, bindings=bindings, kinds=kinds):
                yield guided_finding(
                    node,
                    rule=UTF8_JSON,
                    message="this JSON reader recreates the UTF-8 codec's byte offset error",
                    guide=GUIDE,
                )
            case _:
                pass
