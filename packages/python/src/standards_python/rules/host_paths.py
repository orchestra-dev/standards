from ast import Attribute, BinOp, Call, Div, walk
from typing import Final
lazy from ast import Module, expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict, FrozenOrderedSet
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.catalog import HOST_FILESYSTEM_PATH
from standards_python.rules.data_index import PATH_TYPES
from standards_python.rules.declared_types import value_type
from standards_python.rules.direct_io import OS_PATH, PATH_METHODS
from standards_python.rules.record_fields import NO_DECORATORS, qualified
from standards_python.rules.source import Finding, guided_finding

GUIDE: Final = Guided(
    note=(
        "use `Path` for a file on the host. Keep a repository name as"
        " `PurePosixPath` until you locate the file with `root / name`"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({HOST_FILESYSTEM_PATH: GUIDE})
PURE: Final = FrozenOrderedSet((
    "pathlib.PurePath",
    "pathlib.PurePosixPath",
    "pathlib.PureWindowsPath",
))
OPEN: Final = FrozenOrderedSet(("builtins.open", "io.open", "_io.open"))
PATH_MODULES: Final = ("genericpath", "os.path", "posixpath", "ntpath")
TARGET_METHODS: Final = FrozenOrderedSet((
    "rename",
    "replace",
    "samefile",
    "hardlink_to",
))
DERIVED_NAMES: Final = FrozenOrderedSet((
    "joinpath",
    "relative_to",
    "with_name",
    "with_stem",
    "with_suffix",
))
PAIR: Final = FrozenOrderedSet((
    *(f"{module}.samefile" for module in PATH_MODULES),
    "os.link",
    "os.rename",
    "os.replace",
    "shutil.copy",
    "shutil.copy2",
    "shutil.copyfile",
    "shutil.copytree",
    "shutil.move",
))
FILES: Final = (
    OPEN
    | PAIR
    | FrozenOrderedSet((
        "os.access",
        "os.chdir",
        "os.chmod",
        "os.listdir",
        "os.lstat",
        "os.makedirs",
        "os.mkdir",
        "os.open",
        "os.readlink",
        "os.remove",
        "os.removedirs",
        "os.rmdir",
        "os.scandir",
        "os.stat",
        "os.unlink",
        "os.walk",
        "shutil.rmtree",
        "std.files.file_kind",
        "std.files.file_size",
        "std.files.locked",
        "std.files.read_bytes",
        "std.files.read_toml",
        "std.files.renamed",
        "std.files.write_bytes",
        "std.stream.file_lines",
        *(f"{module}.{name}" for module in PATH_MODULES for name in OS_PATH),
    ))
)


def original(node: expr, *, kinds: SymbolKinds) -> expr:
    match node:
        case Attribute(value=base, attr="parent") | BinOp(left=base, op=Div()):
            return original(base, kinds=kinds)
        case Call(func=Attribute(value=base, attr=method)) if (
            method in DERIVED_NAMES
        ):
            return original(base, kinds=kinds)
        case Call(func=constructor, args=[value], keywords=[]) if (
            qualified(kinds.resolve(constructor)) in PATH_TYPES
        ):
            return original(value, kinds=kinds)
        case _:
            return node


def file_call(node: expr, *, kinds: SymbolKinds) -> str:
    match node:
        case Attribute(value=owner, attr=name) if (
            name in OS_PATH and qualified(kinds.resolve(owner)) == "os.path"
        ):
            return f"os.path.{name}"
        case _:
            return qualified(kinds.resolve(node))


def path_kind(
    node: expr,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> str:
    ref = value_type(node, kinds=kinds, decorators=decorators)
    return qualified(ref.symbol(kinds=kinds)) if ref is not None else ""


def method_arguments(
    call: Call,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> Iterator[expr]:
    match call.func:
        case Attribute(value=owner, attr=method) if (
            method in PATH_METHODS or method in TARGET_METHODS
        ):
            yield owner
        case _:
            return
    if method not in TARGET_METHODS:
        return
    if not any(
        path_kind(node, kinds=kinds, decorators=decorators) in PATH_TYPES
        for node in (owner, original(owner, kinds=kinds))
    ):
        return
    yield from call.args[:1]
    yield from (
        argument.value
        for argument in call.keywords
        if argument.arg in {"target", "other_path"}
    )


def file_arguments(
    call: Call,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> Iterator[expr]:
    yield from method_arguments(call, kinds=kinds, decorators=decorators)
    name = file_call(call.func, kinds=kinds)
    if name not in FILES:
        return
    limit = 2 if name in PAIR else 1
    yield from call.args[:limit]
    for argument in call.keywords:
        if argument.arg in {"file", "path", "src", "dst", "to"}:
            yield argument.value


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str] = NO_DECORATORS,
) -> Iterator[Finding]:
    for call in (node for node in walk(tree) if isinstance(node, Call)):
        for argument in file_arguments(
            call, kinds=kinds, decorators=decorators
        ):
            path = original(argument, kinds=kinds)
            if path_kind(path, kinds=kinds, decorators=decorators) in PURE:
                yield guided_finding(
                    path,
                    rule=HOST_FILESYSTEM_PATH,
                    message="A pure path names a file without locating it on the host",
                    guide=GUIDE,
                )
