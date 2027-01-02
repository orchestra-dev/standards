import re
from ast import Attribute, MatchClass, Name, alias, keyword, parse, walk
from pathlib import PurePosixPath
from typing import Final
lazy from ast import AST
lazy from collections.abc import Iterable, Iterator

from checks.base.imports import imported, source
from checks.base.modules import within
from std.collections import FrozenList, FrozenOrderedSet, OrderedSet
from std.record import record
lazy from checks.base.modules import ModuleName
lazy from std.collections import OrderedMapping

from standards_python.rules.catalog import PYTHON_CODE

USED_BY: Final = PurePosixPath("used-by.toml")
ORIGIN_PARTS: Final = re.compile(r"[/:]")


@record
class OutsideUser:
    repository: str
    commit: str
    names: FrozenList[str]


@record
class UsedBy:
    user: FrozenList[OutsideUser]

    def names(self) -> OrderedSet[str]:
        return FrozenOrderedSet.of(
            name for user in self.user for name in user.names
        )


def mentioned(node: AST) -> Iterator[str]:
    match node:
        case Attribute(attr=name) | Name(id=name) | keyword(arg=str(name)):
            yield name
        case alias(name=name):
            _, _, last = name.rpartition(".")
            yield last
        case MatchClass(kwd_attrs=names):
            yield from names
        case _:
            return


def taken_names(
    path: PurePosixPath,
    *,
    text: str,
    packages: Iterable[ModuleName],
) -> Iterator[str]:
    tree = parse(text)
    found = imported(tree, origin=source(path))
    if any(within(item.module, roots=packages) for item in found):
        for node in walk(tree):
            yield from mentioned(node)


def outside_names(
    sources: OrderedMapping[PurePosixPath, str],
    *,
    offered: OrderedSet[str],
    packages: OrderedSet[ModuleName],
) -> FrozenList[str]:
    taken = FrozenOrderedSet.of(
        name
        for path, text in sources.items()
        if PYTHON_CODE.side(path) == "sources"
        for name in taken_names(path, text=text, packages=packages)
    )
    return FrozenList.of(sorted(offered & taken))


def repository_name(origin: str) -> str:
    *_, owner, name = ORIGIN_PARTS.split(f"/{origin.removesuffix('/')}")
    return f"{owner}/{name.removesuffix('.git')}".removeprefix("/")
