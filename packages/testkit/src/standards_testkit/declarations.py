from ast import AST, Call, Constant, Name, keyword, parse, walk
from itertools import chain
from pathlib import Path
lazy from collections.abc import Iterator
lazy from types import ModuleType

from std.collections import FrozenList


def schema_name(node: AST) -> str | None:
    match node:
        case Call(
            func=Name(id="Schema"),
            keywords=[keyword(arg="name", value=Constant(value=str(name))), *_],
        ):
            return name
        case _:
            return None


def schema_names(text: str) -> Iterator[str]:
    return (
        name
        for node in walk(parse(text))
        if (name := schema_name(node)) is not None
    )


def modules_of(package: ModuleType) -> Iterator[Path]:
    return iter(
        FrozenList.of(
            path
            for folder in package.__path__
            for path in sorted(Path(folder).glob("*.py"))
        )
    )


def package_schema_names(package: ModuleType) -> Iterator[str]:
    return iter(
        FrozenList.of(
            name
            for path in modules_of(package)
            for name in schema_names(path.read_text(encoding="utf-8"))
        )
    )


def declared_schema_names(*packages: ModuleType) -> Iterator[str]:
    groups = FrozenList.of(map(package_schema_names, packages))
    return chain.from_iterable(groups)
