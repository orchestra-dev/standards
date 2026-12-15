from ast import Import, ImportFrom, alias, walk
from typing import Final
lazy from ast import Module
lazy from collections.abc import Iterator

from checks.base.ast_grep import fixed
from checks.base.exceptions import RULES
from checks.base.items import UNNAMED
from std.collections import FrozenOrderedDict, FrozenOrderedSet

from standards_python.rules.catalog import NO_COLLECTIONS_MODULE
from standards_python.rules.source import Finding

ABC: Final = "collections.abc"
PROTOCOLS: Final = FrozenOrderedSet((
    "Callable",
    "Generator",
    "Iterable",
    "Iterator",
))
IMPORT_PROTOCOLS: Final = (
    "import `Callable`, `Generator`, `Iterable`, and `Iterator` individually"
    " from `collections.abc`; use `std.collections` for containers"
)
REPLACEMENTS: Final = FrozenOrderedDict.of({
    "AbstractSet": "use `OrderedSet` from `std.collections`",
    "ChainMap": "merge `FrozenOrderedDict` values as `a | b`. The right operand wins duplicate keys",
    "Collection": "use `OrderedCollection` from `std.collections`",
    "Container": "use `Membership` from `std.collections` for membership alone",
    "Counter": "use `tally(items)` from `std.collections`",
    "Hashable": "declare a protocol with `__hash__` for hashable inputs",
    "ItemsView": "use `OrderedItemsView` from `std.collections`",
    "KeysView": "use `OrderedKeysView` from `std.collections`",
    "Mapping": "use `OrderedMapping` from `std.collections`, or `ReadableMapping` for ordinary mappings",
    "MappingView": "use `OrderedCollection` from `std.collections`",
    "MutableMapping": "build a `FrozenOrderedDict` from `std.collections`",
    "MutableSequence": "build a `FrozenList` from `std.collections`",
    "MutableSet": "build a `FrozenOrderedSet` from `std.collections`",
    "OrderedDict": "use `FrozenOrderedDict` from `std.collections`",
    "Reversible": "use `OrderedCollection` from `std.collections`",
    "Sequence": "use `OrderedSequence` from `std.collections`, or `ReadableSequence` for ordinary sequences",
    "Set": "use `OrderedSet` from `std.collections`",
    "UserDict": "use `FrozenOrderedDict` from `std.collections`",
    "UserList": "use `FrozenList` from `std.collections`",
    "UserString": "use `str` or put it in a record",
    "ValuesView": "use `OrderedValuesView` from `std.collections`",
    "abc": IMPORT_PROTOCOLS,
    "defaultdict": "use `grouped(items, by=key)` from `std.collections`",
    "deque": "return a new `FrozenList` from `std.collections` at each step",
    "namedtuple": "use `@record` from `std.record`",
    "*": IMPORT_PROTOCOLS,
})
NO_REPLACEMENT: Final = (
    "use the value's own type or define a protocol for the operations you use"
)


def restricted(node: alias, *, name: str, advice: str) -> Finding:
    return Finding(
        line=node.lineno,
        column=node.col_offset,
        code=RULES,
        scope=NO_COLLECTIONS_MODULE,
        item=UNNAMED,
        message=fixed(
            f"imports `{name}` from the collections module", note=advice
        ),
    )


def findings(tree: Module) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Import(names=names):
                yield from (
                    restricted(found, name=found.name, advice=IMPORT_PROTOCOLS)
                    for found in names
                    if found.name == "collections"
                    or found.name.startswith("collections.")
                )
            case ImportFrom(level=0, module=str() as module, names=names) if (
                module == "collections" or module.startswith("collections.")
            ):
                yield from (
                    restricted(
                        found,
                        name=f"{module}.{found.name}",
                        advice=REPLACEMENTS.get(found.name, NO_REPLACEMENT),
                    )
                    for found in names
                    if module != ABC or found.name not in PROTOCOLS
                )
            case _:
                pass
