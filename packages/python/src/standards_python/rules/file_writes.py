from ast import (
    AST,
    Assign,
    AsyncFunctionDef,
    Attribute,
    Call,
    ClassDef,
    Constant,
    Expr,
    FunctionDef,
    Module,
    Name,
    Starred,
    With,
    compare,
    walk,
    withitem,
)
from itertools import chain, pairwise
from typing import Final, final
lazy from ast import expr, keyword, stmt
lazy from collections.abc import Iterable, Iterator

from std.collections import FrozenOrderedDict, OrderedMapping
from std.record import stateful

from standards_python.rules.data_index import (
    PATH_TYPES,
    blocks,
    path_value,
    reference,
)
lazy from standards_python.rules.data_index import Bindings

TEMPORARY: Final = "tempfile.NamedTemporaryFile"
REPLACE: Final = (
    "Stage beside the destination to publish a complete file atomically."
    " Review ownership, ACLs and crash durability separately."
)
APPEND: Final = "Preserve the newline and encoding. A short write can leave a partial entry."
EXCLUSIVE: Final = "An existing file stays intact. Handle FileExistsError from a competing writer."
GUIDANCE: Final = (
    "Return the effect from `std.files` in the enclosing pipeline. For a single"
    ' write, preserve its mode. Use `payload >> write(bytes, mode="replace") >> cache`'
    f" for staged publication. {REPLACE}"
    ' Use `line >> write(str, mode="append") >> log` for a log entry.'
    f" {APPEND}"
    ' Use `winner >> write(bytes, mode="exclusive") >> marker` for a first writer.'
    f" {EXCLUSIVE}"
    " Plain writes truncate in place. Keep parent creation and error handling explicit."
    ' For structured data use `write(Toml(Config), mode="replace")` or'
    ' `write(Json(Config, preserve_type=False), mode="replace")` for untagged JSON.'
    " Keep the existing serializer when exact bytes matter."
)


@final
@stateful
class Site:
    opening: Call
    handle: str
    following: Call | None


type Sites = OrderedMapping[Call, Site]


def discarded(line: stmt | None) -> Call | None:
    match line:
        case (
            Expr(value=Call() as call)
            | Assign(targets=[Name(id="_")], value=Call() as call)
        ):
            return call
        case _:
            return None


def single_write(line: stmt | None, *, following: stmt | None) -> Site | None:
    match line:
        case With(
            items=[
                withitem(
                    context_expr=Call() as opening,
                    optional_vars=Name(id=handle),
                )
            ],
            body=[one],
        ):
            pass
        case _:
            return None
    match discarded(one):
        case Call(
            func=Attribute(value=Name(id=receiver), attr="write"),
            args=[value],
            keywords=[],
        ) if receiver == handle and not isinstance(value, Starred):
            return Site(
                opening=opening, handle=handle, following=discarded(following)
            )
        case _:
            return None


def suites(node: AST) -> Iterator[Iterable[stmt]]:
    match node:
        case Module() | ClassDef() | FunctionDef() | AsyncFunctionDef():
            yield node.body
        case _:
            yield from blocks(node)


def candidates(tree: Module) -> Iterator[Site]:
    bodies = (body for node in walk(tree) for body in suites(node))
    return (
        site
        for body in bodies
        for line, following in pairwise(chain(body, (None,)))
        if (site := single_write(line, following=following)) is not None
    )


def sites(tree: Module) -> Sites:
    return FrozenOrderedDict(
        (call, site)
        for site in candidates(tree)
        for call in (site.opening, site.following)
        if call is not None
    )


def destination(site: Site, *, bindings: Bindings) -> expr | None:
    match site.following:
        case Call(
            func=Attribute(
                value=Call(
                    func=constructor,
                    args=[Attribute(value=Name(id=name), attr="name")],
                    keywords=[],
                ),
                attr="replace",
            ),
            args=[target],
            keywords=[],
        ) if (
            name == site.handle
            and reference(constructor, bindings=bindings) in PATH_TYPES
        ):
            return target
        case Call(
            func=replace,
            args=[Attribute(value=Name(id=name), attr="name"), target],
            keywords=[],
        ) if (
            name == site.handle
            and reference(replace, bindings=bindings) == "os.replace"
        ):
            return target
        case _:
            return None


def sibling(site: Site, *, bindings: Bindings) -> bool:
    if (target := destination(site, bindings=bindings)) is None:
        return False
    options = site.opening.keywords
    return any(
        option.arg == "delete"
        and isinstance(option.value, Constant)
        and option.value.value is False
        for option in options
    ) and any(
        option.arg == "dir"
        and isinstance(option.value, Attribute)
        and option.value.attr == "parent"
        and compare(option.value.value, target)
        for option in options
    )


def supported(option: keyword, *, api: str) -> bool:
    match option.arg, option.value:
        case "mode", Constant(value=str()):
            return True
        case "encoding", Constant(value="utf-8" | "UTF-8" | "utf8"):
            return True
        case "dir" | "delete" | "prefix" | "suffix", _:
            return api == TEMPORARY
        case _:
            return False


def literal_mode(site: Site, *, api: str, bindings: Bindings) -> str:
    call = site.opening
    if not all(supported(option, api=api) for option in call.keywords):
        return ""
    match call.func:
        case Attribute(value=base, attr="open") if path_value(
            base, bindings=bindings
        ):
            positional = call.args
        case _ if api == TEMPORARY:
            positional = call.args
        case _ if api in {
            "builtins.open",
            "io.open",
        }:
            positional = call.args[1:]
        case _:
            return ""
    match (
        *positional,
        *(opt.value for opt in call.keywords if opt.arg == "mode"),
    ):
        case [Constant(value=str() as mode)]:
            return mode
        case [] if api == TEMPORARY:
            return "w+b"
        case _:
            return ""


def recommendation(site: Site, *, call: Call, bindings: Bindings) -> str:
    api = reference(site.opening.func, bindings=bindings)
    mode = literal_mode(site, api=api, bindings=bindings)
    kind = "bytes" if "b" in mode else "str"
    if api == TEMPORARY:
        if mode in {"w", "wt", "wb", "w+b", "wb+", "w+"} and sibling(
            site, bindings=bindings
        ):
            return f'use `payload >> write({kind}, mode="replace") >> cache` from `std.files`. {REPLACE}'
        return ""
    if call is not site.opening:
        return ""
    match mode:
        case "a" | "at" | "ab" | "ba" | "ta":
            return f'use `line >> write({kind}, mode="append") >> log` from `std.files`. {APPEND}'
        case "x" | "xt" | "xb" | "bx" | "tx":
            return f'use `winner >> write({kind}, mode="exclusive") >> marker` from `std.files`. {EXCLUSIVE}'
        case _:
            return ""
