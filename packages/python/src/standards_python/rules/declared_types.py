from ast import (
    AST,
    AnnAssign,
    Attribute,
    Call,
    ClassDef,
    Constant,
    FunctionDef,
    Name,
    Subscript,
    TypeAlias,
    arg,
    expr,
)
from typing import Final, final
lazy from typing import TypeGuard

from librarian.core.python_bindings import Defined, SymbolFact
from librarian.core.symbols import SymbolKind
from std.collections import FrozenOrderedSet
from std.record import stateful
lazy from librarian.core.symbol_kinds import SymbolKinds
lazy from std.collections import OrderedSet

from standards_python.rules.record_fields import (
    NO_DECORATORS,
    RECORD_DECORATORS,
    RecordDefinitions,
    qualified,
    unsubscripted,
)
from standards_python.rules.source import unquoted


@final
@stateful
class TypeRef:
    expression: expr
    owner: SymbolFact | None = None
    module: str | None = None

    def child(self, expression: expr, /) -> TypeRef:
        return TypeRef(
            expression=expression, owner=self.owner, module=self.module
        )

    def symbol(self, *, kinds: SymbolKinds) -> SymbolFact | None:
        base = unsubscripted(self.expression)
        if self.owner is None:
            return kinds.resolve(base, module=self.module)
        return kinds.resolve_annotation(base, owner=self.owner)


NO_ALIASES: Final = FrozenOrderedSet[SymbolFact]()


def alias_value(definition: Defined | None, /) -> expr | None:
    match definition:
        case Defined(node=TypeAlias(value=value)) | Defined(value=value):
            return value
        case _:
            return None


def annotation(
    ref: TypeRef,
    *,
    kinds: SymbolKinds,
    seen: OrderedSet[SymbolFact] = NO_ALIASES,
) -> TypeRef | None:
    match ref.expression:
        case Constant(value=str() as quoted):
            return next(
                (
                    annotation(ref.child(node), kinds=kinds, seen=seen)
                    for node in unquoted(quoted)
                ),
                None,
            )
        case _:
            pass
    match ref.symbol(kinds=kinds):
        case SymbolFact(kind=SymbolKind.ALIAS) as fact:
            pass
        case _:
            return ref
    match ref.expression:
        case Subscript():
            return None
        case _:
            pass
    if fact in seen:
        return None
    match alias_value(kinds.definition(fact)):
        case expr() as value:
            return annotation(
                TypeRef(expression=value, owner=fact),
                kinds=kinds,
                seen=seen | FrozenOrderedSet((fact,)),
            )
        case _:
            return None


def annotation_of(node: expr | None, *, owner: SymbolFact) -> TypeRef | None:
    return TypeRef(expression=node, owner=owner) if node is not None else None


def field(
    node: Attribute,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> TypeRef | None:
    reference = value_type(node.value, kinds=kinds, decorators=decorators)
    owner = reference.symbol(kinds=kinds) if reference is not None else None
    if owner is None:
        return None
    definitions = RecordDefinitions(
        kinds=kinds, decorators=RECORD_DECORATORS | decorators
    )
    match kinds.definition(owner):
        case Defined(node=ClassDef() as record) if definitions.decorated(
            record, owner=owner
        ):
            return next(
                (
                    TypeRef(expression=item.annotation, owner=owner)
                    for item in record.body
                    if is_field(item, name=node.attr)
                ),
                None,
            )
        case _:
            return None


def is_field(node: AST, *, name: str) -> TypeGuard[AnnAssign]:
    match node:
        case AnnAssign(target=Name(id=declared)):
            return name == declared
        case _:
            return False


def declaration_type(fact: SymbolFact, *, kinds: SymbolKinds) -> TypeRef | None:
    match kinds.definition(fact):
        case Defined(node=arg(annotation=written)):
            return annotation_of(written, owner=fact)
        case Defined(annotation=expr() as written) if (
            qualified(kinds.resolve_annotation(written, owner=fact))
            != "typing.Final"
        ):
            return TypeRef(expression=written, owner=fact)
        case Defined(value=Call(func=callee)):
            candidate = TypeRef(expression=callee, module=fact.module)
            match candidate.symbol(kinds=kinds):
                case SymbolFact(kind=SymbolKind.CLASS):
                    return candidate
                case _:
                    return None
        case _:
            pass
    return None


def call_type(node: Call, *, kinds: SymbolKinds) -> TypeRef | None:
    candidate = TypeRef(expression=node.func)
    match fact := candidate.symbol(kinds=kinds):
        case None:
            return None
        case SymbolFact(kind=SymbolKind.CLASS | SymbolKind.CONTRACT):
            return candidate
        case _:
            pass
    match kinds.definition(fact):
        case Defined(node=FunctionDef(returns=written)):
            return annotation_of(written, owner=fact)
        case _:
            return None


def value_type(
    node: expr,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str] = NO_DECORATORS,
) -> TypeRef | None:
    ref = value_reference(node, kinds=kinds, decorators=decorators)
    return annotation(ref, kinds=kinds) if ref is not None else None


def value_reference(
    node: expr,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str],
) -> TypeRef | None:
    if fact := kinds.resolve(node):
        return declaration_type(fact, kinds=kinds)
    match node:
        case Call():
            return call_type(node, kinds=kinds)
        case Attribute():
            return field(node, kinds=kinds, decorators=decorators)
        case _:
            return None
