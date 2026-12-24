from ast import Expr, Module
from functools import partial
from keyword import iskeyword
from pathlib import PurePosixPath
from typing import final
lazy from collections.abc import Iterable, Iterator

from librarian.core.python_bindings import ModuleName, ModuleSource
from librarian.core.symbol_kinds import SymbolKinds
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    grouped,
)
from std.record import record
from std.result import Ok
lazy from librarian.core.symbol_kinds import ReadModule
lazy from std.collections import OrderedMapping, OrderedSet

from checks.base.imports import parsed_module, source
from checks.base.modules import module_name
from checks.base.sides import is_data
from checks.base.values import text
from checks.rules.docs.doc_links import (
    depth,
    inline_code,
    named,
    parse,
    span_path,
)
lazy from checks.rules.docs.doc_links import Scope


@final
@record
class Reference:
    document: PurePosixPath
    line: int
    content: str
    definition: str | None

    @property
    def location(self) -> str:
        return f"{self.document}:{self.line}: `{self.content}`"


def module_of(path: PurePosixPath, *, scope: Scope) -> str:
    root = max(
        (part for part in scope.parts if path.is_relative_to(part)),
        key=depth,
        default=PurePosixPath(),
    )
    relative = path.relative_to(root)
    return str(source(relative).module)


def modules(scope: Scope) -> FrozenOrderedDict[str, FrozenList[PurePosixPath]]:
    return grouped(
        (
            path
            for path in scope.files
            if path.suffix in {".py", ".pyw"} and not is_data(path)
        ),
        by=partial(module_of, scope=scope),
    )


def qualified(content: str, *, roots: OrderedSet[str]) -> str | None:
    name = content.removesuffix("()")
    root, dot, _ = name.partition(".")
    if (
        dot
        and root in roots
        and span_path(content) is None
        and all(
            part.isidentifier() and not iskeyword(part)
            for part in name.split(".")
        )
    ):
        return name
    return None


def owning_module(name: str, *, read: ReadModule) -> ModuleSource | None:
    qualified_name = module_name(name)
    parents = (
        qualified_name.parent(level)
        for level in range(len(qualified_name.parts))
    )
    return next(
        (
            found
            for parent in parents
            if (found := read(str(parent)).source) is not None
        ),
        None,
    )


def definition(name: str, *, read: ReadModule) -> str | None:
    if (module := owning_module(name, read=read)) is None:
        return None
    if name == module.module:
        return module.file.as_posix()
    owner = module.module
    member = name.removeprefix(owner)
    match parsed_module(f"import {owner} as subject\nsubject{member}"):
        case Ok(Module(body=[_, Expr(value=node)]) as tree):
            probe = ModuleSource(
                module=ModuleName("<documentation>"),
                file=PurePosixPath("<documentation>"),
                tree=tree,
            )
            if fact := SymbolKinds(probe, read=read).resolve(node):
                return f"{fact.file.as_posix()}:{fact.line}:{fact.name}"
        case _:
            pass
    return None


def code_spans(source: str) -> Iterator[tuple[int, str]]:
    return (
        pair
        for token in parse(source)
        if token.type == "inline"
        for pair in inline_code(token)
    )


def references(
    scope: Scope,
    *,
    texts: OrderedMapping[PurePosixPath, str],
    roots: OrderedSet[str],
    read: ReadModule,
) -> Iterator[Reference]:
    files = named(scope.files)
    return (
        Reference(
            document=document.relative_to(scope.prefix),
            line=line,
            content=content,
            definition=definition(name, read=read),
        )
        for document in scope.sources
        for line, content in code_spans(text(texts, path=document))
        if content not in files
        if (name := qualified(content, roots=roots)) is not None
    )


def namespaces(
    modules: Iterable[str],
) -> OrderedSet[str]:
    return FrozenOrderedSet(module_name(name).top() for name in modules)


def findings(references: Iterable[Reference]) -> Iterator[str]:
    return (
        f"{reference.location}; fix: name an existing Python definition or update the example"
        for reference in references
        if reference.definition is None
    )
