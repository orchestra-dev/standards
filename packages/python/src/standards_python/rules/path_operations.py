from ast import Constant, keyword
from enum import Enum, auto
from typing import Final
lazy from ast import Call, expr

from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedMapping, OrderedSet

from standards_python.rules import std_api
from standards_python.rules.data_index import path_value, reference
lazy from standards_python.rules.data_index import Bindings

MKDIR: Final = "pathlib.Path.mkdir"
PREPARE: Final = (
    "use `folder >> ensured_directory` from `std.files` for"
    " `mkdir(parents=True, exist_ok=True)` with the default mode."
    " In a `@step` over `@do`, use `yield from (target.parent >> ensured_directory)`"
    " and return the target. Then use `prepare_parent >> locked[guard](replace)`"
    " to prepare the directory before taking the lock and replacing the file."
    " Leave preparation out when the lock or write requires an existing parent"
)
CHILD: Final = (
    "use `folder >> ensured_child` from `std.files` for `mkdir(exist_ok=True)`"
    " with the default mode. It creates only the last folder and fails with"
    " `FileNotFoundError` when the parent is missing. To create several levels below an"
    " existing root, use `streamed(levels) >> ensured_child ^ drain()`"
)
PRESERVE: Final = (
    "keep a named shell operation that preserves the mode, handling of existing directories"
    " and missing ancestors, and any restriction on which directories below a root it can create"
)
UNLINK: Final = "pathlib.Path.unlink"
RESOLVE: Final = "pathlib.Path.resolve"
REQUIRED: Final = (
    "use `path >> unlinked` from `std.files`. A missing file fails the step"
)
OPTIONAL: Final = (
    "use `(path >> unlinked).on(FileNotFoundError) | Ok(None)` for the removal alone."
    " Do this before starting the tool so a missing executable still fails."
    " Remove a symlink without touching its target. Skip existence prechecks."
    " Let directory and permission errors prevent launch"
)
FUTURE: Final = (
    "use `path >> resolved_path` from `std.files` when only missing components are acceptable."
    " It follows symlinks before `..` and reports loops, permission failures and"
    " non-directory ancestors. Use `dependencies >> resolved_path ^ FrozenList`"
    " for ordered paths. Check workspace membership separately"
)
STRICT: Final = "preserve `strict=True` so a missing input still fails"
BEST_EFFORT: Final = "keep best-effort lookup if the caller relies on it"
INPUT_CALL: Final = (
    "`path >> blocking.step(catching=OSError)(Path.resolve)(strict=True)`"
)
DEFAULT_CALL: Final = "`blocking.call(path.resolve, catching=OSError)`"
GUIDANCE: Final = (
    f"For directories, {PREPARE}. When the parent must exist, {CHILD}. For other creation policies, {PRESERVE}."
    f" For `unlink()` or `missing_ok=False`, {REQUIRED}. With `missing_ok=True`, {OPTIONAL}."
    f" For future outputs, {FUTURE}. This can expose errors hidden by default resolution."
    f" With `std.blocking`, {BEST_EFFORT} using {DEFAULT_CALL}."
    f" For required inputs, {STRICT} with {INPUT_CALL}. Keep dynamic flags under caller control."
)


class Argument(Enum):
    DISABLED = auto()
    ENABLED = auto()
    ALLOW_MISSING = auto()
    DYNAMIC = auto()


def positional(node: Call, *, bindings: Bindings) -> FrozenList[expr]:
    match node.args:
        case [first, *rest] if path_value(first, bindings=bindings):
            return FrozenList.of(rest)
        case _:
            return FrozenList.of(node.args)


def default_mode(mode: expr | None) -> bool:
    match mode:
        case None | Constant(value=0o777):
            return True
        case _:
            return False


def creation(options: OrderedMapping[str | None, expr]) -> str:
    match options:
        case {"exist_ok": Constant(value=True), **policy} if default_mode(
            options.get("mode")
        ):
            pass
        case _:
            return PRESERVE
    match FrozenOrderedDict.of_pairs(
        (name, value) for name, value in policy.items() if name != "mode"
    ):
        case {"parents": Constant(value=True), **rest} if not rest:
            return PREPARE
        case {"parents": Constant(value=False), **rest} if not rest:
            return CHILD
        case rest if not rest:
            return CHILD
        case _:
            return PRESERVE


def directory(node: Call, *, bindings: Bindings) -> str:
    match positional(node, bindings=bindings):
        case []:
            given = ()
        case [mode]:
            given = (("mode", mode),)
        case [mode, parents]:
            given = (("mode", mode), ("parents", parents))
        case [mode, parents, exists]:
            given = (("mode", mode), ("parents", parents), ("exist_ok", exists))
        case _:
            return PRESERVE
    options = FrozenOrderedDict(
        *given, *((item.arg, item.value) for item in node.keywords)
    )
    if len(options) != len(given) + len(node.keywords):
        return PRESERVE
    return creation(options)


def argument(node: Call, *, name: str, bindings: Bindings) -> Argument:
    match positional(node, bindings=bindings), node.keywords:
        case [], []:
            return Argument.DISABLED
        case [value], []:
            pass
        case [], [keyword(arg=flag, value=value)] if flag == name:
            pass
        case _:
            return Argument.DYNAMIC
    match value:
        case Constant(value=True):
            return Argument.ENABLED
        case Constant(value=False):
            return Argument.DISABLED
        case _ if (
            reference(value, bindings=bindings) == "os.path.ALLOW_MISSING"
        ):
            return Argument.ALLOW_MISSING
        case _:
            return Argument.DYNAMIC


def removal(node: Call, *, bindings: Bindings) -> str:
    match argument(node, name="missing_ok", bindings=bindings):
        case Argument.DISABLED:
            return REQUIRED
        case Argument.ENABLED:
            return OPTIONAL
        case _:
            return (
                "keep the caller's flag. Set `removal = path >> unlinked` and return"
                " `(removal.on(FileNotFoundError) | Ok(None)) if missing_ok else removal`."
                " Handle absence on the removal alone, before launching the tool"
            )


def resolution(
    node: Call,
    *,
    bindings: Bindings,
    provided: OrderedSet[str],
) -> str:
    match argument(node, name="strict", bindings=bindings):
        case Argument.ALLOW_MISSING:
            return FUTURE
        case Argument.ENABLED:
            note = STRICT
            operation = INPUT_CALL
        case Argument.DISABLED:
            note = (
                f"{BEST_EFFORT}. For a future output, {FUTURE}."
                " Default resolution can hide these errors. Preserve its behavior when needed"
            )
            operation = DEFAULT_CALL
        case _:
            note = "keep the caller's `strict` value, including any decision to tolerate absence"
            operation = "`path >> blocking.step(catching=OSError)(Path.resolve)(strict=strict)`"
    if std_api.BLOCKING in provided:
        return f"{note}. Use {operation} with `blocking` from `std`"
    return f"{note}. Keep the original lookup in a named shell adapter on this std pin"
