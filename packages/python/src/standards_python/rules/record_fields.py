from ast import (
    AnnAssign,
    Attribute,
    BinOp,
    BitOr,
    Call,
    ClassDef,
    Constant,
    Name,
    Starred,
    Subscript,
    Tuple,
    TypeAlias,
    TypeVar,
    unparse,
    walk,
)
from dataclasses import field, replace
from typing import Final, final
lazy from ast import Module, expr
lazy from collections.abc import Iterable, Iterator, Sequence

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from librarian.core.symbols import SymbolKind
from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.record import record
lazy from librarian.core.python_bindings import SymbolFact
lazy from librarian.core.symbol_kinds import SymbolKinds

from standards_python.rules.catalog import RECORD_FIELD_VALUE_TYPE
from standards_python.rules.source import Finding, guided_finding, unquoted

FIELD_GUIDANCE: Final = Guided(
    note=(
        "use a frozen collection of value types or a record."
        " Keep live runtime objects in a regular class"
    ),
    topic=Topic.TYPES,
)
GUIDANCE: Final = FrozenOrderedDict.of({
    RECORD_FIELD_VALUE_TYPE: FIELD_GUIDANCE,
})
RECORD_DECORATORS: Final = FrozenOrderedSet((
    "std.record.record",
    "std.record.error",
))
NO_DECORATORS: Final = FrozenOrderedSet[str]()
VALUE_TYPES: Final = FrozenOrderedSet((
    "builtins.bool",
    "builtins.int",
    "builtins.float",
    "builtins.complex",
    "builtins.str",
    "builtins.bytes",
    "builtins.range",
    "types.NoneType",
    "datetime.date",
    "datetime.time",
    "datetime.datetime",
    "datetime.timedelta",
    "decimal.Decimal",
    "_decimal.Decimal",
    "fractions.Fraction",
))
VALUE_BASES: Final = FrozenOrderedSet((
    "pathlib.PurePath",
    "builtins.BaseException",
))
FROZEN_GENERICS: Final = FrozenOrderedSet((
    "builtins.tuple",
    "builtins.frozenset",
    "builtins.frozendict",
    "std.collections.FrozenList",
    "std.collections.FrozenOrderedSet",
    "std.collections.FrozenOrderedDict",
    "std.result.Ok",
    "std.result.Err",
    "std.result.Result",
))
TYPING_MODULES: Final = FrozenOrderedSet(("typing", "typing_extensions"))
TYPING_GENERICS: Final = FrozenOrderedSet((
    "Union",
    "Optional",
    "Tuple",
    "FrozenSet",
    "Unpack",
))
EMPTY_TYPES: Final = FrozenOrderedSet(("Never", "NoReturn"))
TUPLES: Final = FrozenOrderedSet(("builtins.tuple", "typing.Tuple"))


@final
@record
class Scope:
    owner: SymbolFact
    seen: FrozenOrderedSet[SymbolFact]
    deferred: bool = True
    arguments: FrozenOrderedDict[str, str | None] = field(
        default_factory=FrozenOrderedDict
    )

    def within(self, owner: SymbolFact, *, deferred: bool = True) -> Scope:
        return Scope(
            owner=owner,
            seen=self.seen | FrozenOrderedSet((owner,)),
            deferred=deferred,
            arguments=self.arguments,
        )


def qualified(fact: SymbolFact | None) -> str:
    return f"{fact.module}.{fact.name}" if fact is not None else ""


def typing_form(fact: SymbolFact | None) -> str:
    return (
        fact.name if fact is not None and fact.module in TYPING_MODULES else ""
    )


def unsubscripted(node: expr) -> expr:
    return node.value if isinstance(node, Subscript) else node


@final
class Records:
    def __init__(
        self, kinds: SymbolKinds, *, decorators: FrozenOrderedSet[str]
    ) -> None:
        self.kinds = kinds
        self.decorators = RECORD_DECORATORS | decorators

    def decorated(self, node: ClassDef, *, owner: SymbolFact) -> bool:
        return any(
            qualified(
                self.kinds.resolve(
                    decorator.func
                    if isinstance(decorator, Call)
                    else decorator,
                    module=owner.module,
                )
            )
            in self.decorators
            for decorator in node.decorator_list
        )

    def resolve(self, node: expr, *, scope: Scope) -> SymbolFact | None:
        if scope.deferred:
            return self.kinds.resolve_annotation(node, owner=scope.owner)
        return self.kinds.resolve(node, module=scope.owner.module)

    def inherits_value_base(
        self, fact: SymbolFact | None, *, seen: FrozenOrderedSet[SymbolFact]
    ) -> bool:
        if qualified(fact) in VALUE_BASES:
            return True
        if fact is None or fact in seen:
            return False
        definition = self.kinds.definition(fact)
        if definition is None or not isinstance(definition.node, ClassDef):
            return False
        return any(
            self.inherits_value_base(
                self.kinds.resolve(unsubscripted(base), module=fact.module),
                seen=seen | FrozenOrderedSet((fact,)),
            )
            for base in definition.node.bases
        )

    def invalid_class(
        self, node: ClassDef, *, scope: Scope, shown: expr
    ) -> str | None:
        if self.decorated(node, owner=scope.owner):
            return next(
                (
                    invalid
                    for _, invalid in self.invalid_fields(node, scope=scope)
                ),
                None,
            ) or self.invalid_record_bases(node, scope=scope)
        if self.inherits_value_base(scope.owner, seen=FrozenOrderedSet()):
            return None
        return unparse(shown)

    def invalid_record_bases(
        self, node: ClassDef, *, scope: Scope
    ) -> str | None:
        outer = scope.within(scope.owner, deferred=False)
        return self.first_invalid(
            (
                base
                for base in node.bases
                if self.record_base(base, scope=outer)
            ),
            scope=outer,
        )

    def record_base(self, node: expr, *, scope: Scope) -> bool:
        base = self.resolve(unsubscripted(node), scope=scope)
        if base is None:
            return False
        definition = self.kinds.definition(base)
        return (
            definition is not None
            and isinstance(definition.node, ClassDef)
            and self.decorated(definition.node, owner=base)
        )

    def assignment_target(
        self, definition: Defined, *, fact: SymbolFact
    ) -> expr | None:
        match definition.value:
            case Name() | Attribute() | Subscript() | BinOp() as target:
                return target
            case Call(func=maker, args=[_, underlying]) if (
                typing_form(self.kinds.resolve(maker, module=fact.module))
                == "NewType"
            ):
                return underlying
            case Constant() as target if fact.kind is SymbolKind.ALIAS:
                return target
            case _:
                return None

    def invalid_reference(
        self, fact: SymbolFact, *, scope: Scope, shown: expr, field: bool
    ) -> str | None:
        if fact.kind is SymbolKind.TYPE_PARAMETER and fact not in scope.seen:
            return self.invalid_parameter(fact, scope=scope)
        if (
            fact in scope.seen
            or qualified(fact) in VALUE_TYPES | VALUE_BASES | FROZEN_GENERICS
            or typing_form(fact) in EMPTY_TYPES | TYPING_GENERICS
            or fact.enum_members is not None
        ):
            return None
        match self.kinds.definition(fact):
            case Defined(node=ClassDef() as node):
                return self.invalid_class(
                    node, scope=scope.within(fact), shown=shown
                )
            case Defined(node=TypeAlias(value=value)):
                return self.invalid(
                    value, scope=scope.within(fact), field=field
                )
            case Defined() as definition if (
                target := self.assignment_target(definition, fact=fact)
            ) is not None:
                return self.invalid(
                    target,
                    scope=scope.within(fact, deferred=False),
                    field=field,
                )
            case _:
                return unparse(shown)

    def invalid_parameter(
        self, fact: SymbolFact, *, scope: Scope
    ) -> str | None:
        name = qualified(fact)
        if name in scope.arguments:
            return scope.arguments.get(name)
        definition = self.kinds.definition(fact)
        if definition is None:
            return None
        match definition.node, definition.value:
            case TypeVar(default_value=expr() as default), _:
                return self.invalid(default, scope=scope.within(fact))
            case _, Call(keywords=keywords):
                default = next(
                    (pair.value for pair in keywords if pair.arg == "default"),
                    None,
                )
                return (
                    self.invalid(
                        default, scope=scope.within(fact, deferred=False)
                    )
                    if default is not None
                    else None
                )
            case _:
                return None

    def bound_arguments(
        self, fact: SymbolFact, arguments: Sequence[expr], *, scope: Scope
    ) -> FrozenOrderedDict[str, str | None]:
        if fact in scope.seen or qualified(fact) in FROZEN_GENERICS:
            return FrozenOrderedDict()
        definition = self.kinds.definition(fact)
        if definition is None or not isinstance(
            definition.node, ClassDef | TypeAlias
        ):
            return FrozenOrderedDict()
        parameters = definition.node.type_params
        if len(arguments) > len(parameters) or any(
            not isinstance(parameter, TypeVar) for parameter in parameters
        ):
            return FrozenOrderedDict()
        return FrozenOrderedDict(
            (
                f"{qualified(fact)}.{parameter.name}",
                self.invalid(argument, scope=scope),
            )
            for parameter, argument in zip(parameters, arguments, strict=False)
            if isinstance(parameter, TypeVar)
        )

    def invalid_name(
        self, node: expr, *, scope: Scope, field: bool
    ) -> str | None:
        fact = self.resolve(node, scope=scope)
        if field and typing_form(fact) == "ClassVar":
            return None
        if fact is None:
            return unparse(node)
        return self.invalid_reference(
            fact, scope=scope, shown=node, field=field
        )

    def first_invalid(
        self, nodes: Iterable[expr], *, scope: Scope
    ) -> str | None:
        return next(
            (
                invalid
                for node in nodes
                if (
                    invalid := self.invalid(
                        node.value if isinstance(node, Starred) else node,
                        scope=scope,
                    )
                )
                is not None
            ),
            None,
        )

    def invalid_application(
        self, node: Subscript, *, scope: Scope, field: bool
    ) -> str | None:
        fact = self.resolve(node.value, scope=scope)
        form = typing_form(fact)
        arguments = (
            node.slice.elts if isinstance(node.slice, Tuple) else (node.slice,)
        )
        if form == "Literal" or (form == "ClassVar" and field):
            return None
        if form == "Annotated":
            first = next(iter(arguments), None)
            return (
                self.invalid(first, scope=scope, field=field)
                if first is not None
                else unparse(node)
            )
        if fact is None:
            return unparse(node)
        if bound := self.bound_arguments(fact, arguments, scope=scope):
            return self.invalid_reference(
                fact,
                scope=replace(scope, arguments=scope.arguments | bound),
                shown=node,
                field=field,
            )
        return self.invalid_reference(
            fact, scope=scope, shown=node, field=field
        ) or self.first_invalid(
            (
                each
                for each in arguments
                if not (
                    qualified(fact) in TUPLES
                    and isinstance(each, Constant)
                    and each.value is Ellipsis
                )
            ),
            scope=scope,
        )

    def invalid(
        self, node: expr, *, scope: Scope, field: bool = False
    ) -> str | None:
        match node:
            case Constant(value=None):
                return None
            case Constant(value=str() as text):
                reference = next(unquoted(text), None)
                return (
                    self.invalid(
                        reference, scope=scope.within(scope.owner), field=field
                    )
                    if reference is not None
                    else unparse(node)
                )
            case BinOp(left=left, op=BitOr(), right=right):
                return self.first_invalid((left, right), scope=scope)
            case Subscript():
                return self.invalid_application(node, scope=scope, field=field)
            case Name() | Attribute():
                return self.invalid_name(node, scope=scope, field=field)
            case _:
                return unparse(node)

    def invalid_fields(
        self, node: ClassDef, *, scope: Scope
    ) -> Iterator[tuple[AnnAssign, str]]:
        for member in node.body:
            if (
                isinstance(member, AnnAssign)
                and isinstance(member.target, Name)
                and (
                    invalid := self.invalid(
                        member.annotation, scope=scope, field=True
                    )
                )
                is not None
            ):
                yield member, invalid


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    decorators: FrozenOrderedSet[str] = NO_DECORATORS,
) -> Iterator[Finding]:
    records = Records(kinds, decorators=decorators)
    for node in walk(tree):
        if (
            isinstance(node, ClassDef)
            and (owner := kinds.declared(node)) is not None
            and records.decorated(node, owner=owner)
        ):
            scope = Scope(owner=owner, seen=FrozenOrderedSet((owner,)))
            for member, invalid in records.invalid_fields(node, scope=scope):
                field = unparse(member.target)
                yield guided_finding(
                    member,
                    rule=RECORD_FIELD_VALUE_TYPE,
                    message=f"Record field `{owner.name}.{field}` holds `{invalid}`, which is outside the record value types",
                    guide=FIELD_GUIDANCE,
                )
