from ast import (
    AnnAssign,
    Assign,
    AsyncFunctionDef,
    ClassDef,
    FunctionDef,
    Name,
    TypeAlias,
)
lazy from ast import stmt
lazy from collections.abc import Iterable, Iterator


def private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__") and name != "_"


def special(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def defined(node: stmt) -> Iterator[str]:
    match node:
        case (
            ClassDef(name=name)
            | FunctionDef(name=name)
            | AsyncFunctionDef(name=name)
        ):
            yield name
        case AnnAssign(target=Name(id=name)) | TypeAlias(name=Name(id=name)):
            yield name
        case Assign(targets=targets):
            yield from (
                target.id for target in targets if isinstance(target, Name)
            )
        case _:
            return


def exported(body: Iterable[stmt]) -> Iterator[str]:
    for node in body:
        for name in defined(node):
            if not private(name):
                yield name
        match node:
            case ClassDef(name=name, body=members) if not private(name):
                yield from exported(members)
            case _:
                pass
