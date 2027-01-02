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
from enum import Enum, auto
from itertools import islice
from typing import Final, NamedTuple, final
lazy from ast import Module, expr
lazy from collections.abc import Iterable, Iterator

from checks.base.guidance import Guided, Topic
from librarian.core.python_bindings import Defined
from librarian.core.symbols import SymbolKind
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
    OrderedSet,
)
from std.record import amend, field, record, stateful, to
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
RECORD_DECORATORS: Final = FrozenOrderedSet[str](
    "std.record.record", "std.record.error"
)
DATACLASS_DECORATORS: Final = FrozenOrderedSet(
    "dataclasses.dataclass", "std.record.stateful"
)
NO_DECORATORS: Final = FrozenOrderedSet[str]()
VALUE_TYPES: Final = FrozenOrderedSet(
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
)
VALUE_BASES: Final = FrozenOrderedSet(
    "pathlib.PurePath",
    "builtins.BaseException",
    "std.schema.Text",
    "std.schema.Whole",
)
FROZEN_GENERICS: Final = FrozenOrderedSet(
    "builtins.tuple",
    "builtins.frozenset",
    "builtins.frozendict",
    "std.collections.FrozenList",
    "std.collections.FrozenOrderedSet",
    "std.collections.FrozenOrderedDict",
    "std.collections.Relation",
    "std.result.Ok",
    "std.result.Err",
    "std.result.Result",
    "std._fields.Flag",
    "std._fields.Length",
    "std._fields.OneOf",
    "std._fields.Option",
    "std._fields.Pattern",
    "std._fields.Positional",
    "std._fields.Range",
)
TYPING_MODULES: Final = FrozenOrderedSet("typing", "typing_extensions")
TYPING_GENERICS: Final = FrozenOrderedSet(
    "Union", "Optional", "Tuple", "FrozenSet", "Unpack"
)
EMPTY_TYPES: Final = FrozenOrderedSet("Never", "NoReturn")
TUPLES: Final = FrozenOrderedSet("builtins.tuple", "typing.Tuple")


class Resolution(Enum):
    ANNOTATION = auto()
    DEFINITION = auto()


class AnnotationSite(Enum):
    FIELD = auto()
    TYPE_ARGUMENT = auto()


@record
class Scope:
    owner: SymbolFact
    seen: FrozenOrderedSet[SymbolFact]
    resolution: Resolution = Resolution.ANNOTATION
    arguments: FrozenOrderedDict[str, str | None] = field(
        default_factory=FrozenOrderedDict
    )

    def within(
        self,
        owner: SymbolFact,
        *,
        resolution: Resolution = Resolution.ANNOTATION,
    ) -> Scope:
        return Scope(
            owner=owner,
            seen=self.seen | FrozenOrderedSet(owner),
            resolution=resolution,
            arguments=self.arguments,
        )


@final
class ClassScope(NamedTuple):
    node: ClassDef
    scope: Scope
    anchor: expr | None = None


@final
class DeclaredField(NamedTuple):
    name: str
    annotation: expr
    place: AnnAssign | expr
    scope: Scope


def merged_ancestors(
    rows: OrderedSequence[OrderedSequence[ClassScope]],
) -> Iterator[ClassScope]:
    tails = FrozenOrderedSet.of(
        item.scope.owner for row in rows for item in islice(row, 1, None)
    )
    head = next(
        (
            item
            for row in rows
            if (item := next(iter(row), None)) is not None
            and item.scope.owner not in tails
        ),
        None,
    )
    if head is None:
        return
    yield head
    yield from merged_ancestors(
        FrozenList.of(
            FrozenList.of(islice(row, 1, None))
            if row and next(iter(row)).scope.owner == head.scope.owner
            else row
            for row in rows
        )
    )


def qualified(fact: SymbolFact | None) -> str:
    return f"{fact.module}.{fact.name}" if fact is not None else ""


def typing_form(fact: SymbolFact | None) -> str:
    return (
        fact.name if fact is not None and fact.module in TYPING_MODULES else ""
    )


def unsubscripted(node: expr) -> expr:
    return node.value if isinstance(node, Subscript) else node


def arguments_of(node: Subscript) -> FrozenList[expr]:
    return FrozenList.of(
        node.slice.elts if isinstance(node.slice, Tuple) else (node.slice,)
    )


def payload_arguments(
    arguments: Iterable[expr],
    *,
    factory: SymbolFact,
) -> Iterator[expr]:
    if qualified(factory) in TUPLES:
        yield from (
            each
            for each in arguments
            if not (isinstance(each, Constant) and each.value is Ellipsis)
        )
        return
    yield from arguments


@final
class InvalidField(NamedTuple):
    place: AnnAssign | expr
    name: str
    annotation: str


@stateful
class RecordDefinitions:
    kinds: SymbolKinds
    decorators: OrderedSet[str]

    def names_of_decorators(
        self,
        node: ClassDef,
        *,
        owner: SymbolFact,
    ) -> Iterator[str]:
        return (
            qualified(
                self.kinds.resolve(
                    decorator.func
                    if isinstance(decorator, Call)
                    else decorator,
                    module=owner.module,
                )
            )
            for decorator in node.decorator_list
        )

    def decorated(self, node: ClassDef, *, owner: SymbolFact) -> bool:
        return any(
            name in self.decorators
            for name in self.names_of_decorators(node, owner=owner)
        )

    def resolve(self, node: expr, *, scope: Scope) -> SymbolFact | None:
        if scope.resolution is Resolution.ANNOTATION:
            return self.kinds.resolve_annotation(node, owner=scope.owner)
        return self.kinds.resolve(node, module=scope.owner.module)

    def inherits_value_base(
        self,
        fact: SymbolFact | None,
        *,
        seen: OrderedSet[SymbolFact],
    ) -> bool:
        if (
            (known := qualified(fact) in VALUE_BASES)
            or fact is None
            or fact in seen
        ):
            return known
        match self.kinds.definition(fact):
            case Defined(node=ClassDef() as record):
                pass
            case _:
                return False
        bases = (
            self.kinds.resolve(unsubscripted(base), module=fact.module)
            for base in record.bases
        )
        visited = seen | FrozenOrderedSet(fact)
        return any(
            self.inherits_value_base(base, seen=visited) for base in bases
        )

    def assignment_target(
        self,
        definition: Defined,
        *,
        fact: SymbolFact,
    ) -> expr | None:
        match definition.value, fact:
            case (Name() | Attribute() | Subscript() | BinOp()) as target, _:
                return target
            case Call(func=maker, args=[_, underlying]), _ if (
                typing_form(self.kinds.resolve(maker, module=fact.module))
                == "NewType"
            ):
                return underlying
            case Constant() as target, SymbolFact(kind=SymbolKind.ALIAS):
                return target
            case _:
                return None

    def declared_fields(self, shape: ClassScope) -> Iterator[DeclaredField]:
        makers = self.decorators | DATACLASS_DECORATORS
        if any(
            name in makers
            for name in self.names_of_decorators(
                shape.node, owner=shape.scope.owner
            )
        ):
            for member in shape.node.body:
                match member:
                    case AnnAssign(target=Name(id=name)):
                        yield DeclaredField(
                            name=name,
                            annotation=member.annotation,
                            place=shape.anchor or member,
                            scope=shape.scope,
                        )
                    case _:
                        pass


@stateful
class Records:
    definitions: RecordDefinitions

    def invalid_class(
        self,
        node: ClassDef,
        *,
        scope: Scope,
        shown: expr,
    ) -> str | None:
        if self.definitions.decorated(node, owner=scope.owner):
            return next(
                (
                    invalid
                    for _, _, invalid in self.invalid_fields(node, scope=scope)
                ),
                None,
            )
        if self.definitions.inherits_value_base(
            scope.owner, seen=FrozenOrderedSet()
        ):
            return None
        return unparse(shown)

    def parent(self, base: expr, *, child: ClassScope) -> ClassScope | None:
        outer = amend(child.scope, to(Scope, resolution=Resolution.DEFINITION))
        fact = self.definitions.resolve(unsubscripted(base), scope=outer)
        if fact is None or fact in outer.seen:
            return None
        match self.definitions.kinds.definition(fact):
            case Defined(node=ClassDef() as record):
                pass
            case _:
                return None
        bound = (
            self.bound_arguments(fact, arguments_of(base), scope=outer)
            if isinstance(base, Subscript)
            else FrozenOrderedDict[str, str | None]()
        )
        return ClassScope(
            node=record,
            scope=amend(
                outer.within(fact), to(Scope, arguments=outer.arguments | bound)
            ),
            anchor=child.anchor or base,
        )

    def ancestors(self, shape: ClassScope) -> OrderedSequence[ClassScope]:
        parents = FrozenList.of(
            parent
            for base in shape.node.bases
            if (parent := self.parent(base, child=shape)) is not None
        )
        return FrozenList(
            shape,
            *merged_ancestors(
                FrozenList(*map(self.ancestors, parents), parents)
            ),
        )

    def invalid_reference(
        self,
        fact: SymbolFact,
        *,
        scope: Scope,
        shown: expr,
        site: AnnotationSite,
    ) -> str | None:
        match fact:
            case SymbolFact(kind=SymbolKind.TYPE_PARAMETER) if (
                fact not in scope.seen
            ):
                return self.invalid_parameter(fact, scope=scope)
            case _:
                pass
        if (
            fact in scope.seen
            or qualified(fact) in VALUE_TYPES | VALUE_BASES | FROZEN_GENERICS
            or typing_form(fact) in EMPTY_TYPES | TYPING_GENERICS
            or fact.enum_members is not None
        ):
            return None
        match self.definitions.kinds.definition(fact):
            case Defined(node=ClassDef() as node):
                return self.invalid_class(
                    node, scope=scope.within(fact), shown=shown
                )
            case Defined(node=TypeAlias(value=value)):
                return self.invalid(value, scope=scope.within(fact), site=site)
            case Defined() as definition if (
                target := self.definitions.assignment_target(
                    definition, fact=fact
                )
            ) is not None:
                return self.invalid(
                    target,
                    scope=scope.within(fact, resolution=Resolution.DEFINITION),
                    site=site,
                )
            case _:
                return unparse(shown)

    def invalid_parameter(
        self,
        fact: SymbolFact,
        *,
        scope: Scope,
    ) -> str | None:
        name = qualified(fact)
        if name in scope.arguments:
            return scope.arguments.get(name)
        definition = self.definitions.kinds.definition(fact)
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
                        default,
                        scope=scope.within(
                            fact, resolution=Resolution.DEFINITION
                        ),
                    )
                    if default is not None
                    else None
                )
            case _:
                return None

    def bound_arguments(
        self,
        fact: SymbolFact,
        arguments: OrderedSequence[expr],
        *,
        scope: Scope,
    ) -> OrderedMapping[str, str | None]:
        if fact in scope.seen or qualified(fact) in FROZEN_GENERICS:
            return FrozenOrderedDict()
        match self.definitions.kinds.definition(fact):
            case Defined(node=(ClassDef() | TypeAlias()) as record):
                pass
            case _:
                return FrozenOrderedDict()
        parameters = record.type_params
        if len(arguments) > len(parameters) or any(
            not isinstance(parameter, TypeVar) for parameter in parameters
        ):
            return FrozenOrderedDict()
        supplied = iter(arguments)
        return FrozenOrderedDict.of_pairs(
            (
                f"{qualified(fact)}.{parameter.name}",
                self.invalid(argument, scope=scope),
            )
            for parameter in parameters
            if isinstance(parameter, TypeVar)
            if (argument := next(supplied, None))
        )

    def invalid_name(
        self,
        node: expr,
        *,
        scope: Scope,
        site: AnnotationSite,
    ) -> str | None:
        fact = self.definitions.resolve(node, scope=scope)
        if site is AnnotationSite.FIELD and typing_form(fact) == "ClassVar":
            return None
        if fact is None:
            return unparse(node)
        return self.invalid_reference(fact, scope=scope, shown=node, site=site)

    def first_invalid(
        self,
        nodes: Iterable[expr],
        *,
        scope: Scope,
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
        self,
        node: Subscript,
        *,
        scope: Scope,
        site: AnnotationSite,
    ) -> str | None:
        fact = self.definitions.resolve(node.value, scope=scope)
        form = typing_form(fact)
        arguments = arguments_of(node)
        if form == "Literal" or (
            form == "ClassVar" and site is AnnotationSite.FIELD
        ):
            return None
        if form == "Annotated":
            first = next(iter(arguments), None)
            return (
                self.invalid(first, scope=scope, site=site)
                if first is not None
                else unparse(node)
            )
        if fact is None:
            return unparse(node)
        if bound := self.bound_arguments(fact, arguments, scope=scope):
            return self.invalid_reference(
                fact,
                scope=amend(
                    scope, to(Scope, arguments=scope.arguments | bound)
                ),
                shown=node,
                site=site,
            )
        return self.invalid_reference(
            fact, scope=scope, shown=node, site=site
        ) or self.first_invalid(
            payload_arguments(arguments, factory=fact), scope=scope
        )

    def invalid(
        self,
        node: expr,
        *,
        scope: Scope,
        site: AnnotationSite = AnnotationSite.TYPE_ARGUMENT,
    ) -> str | None:
        match node:
            case Constant(value=None):
                return None
            case Constant(value=str() as text):
                reference = next(unquoted(text), None)
                return (
                    self.invalid(
                        reference, scope=scope.within(scope.owner), site=site
                    )
                    if reference is not None
                    else unparse(node)
                )
            case BinOp(left=left, op=BitOr(), right=right):
                return self.first_invalid((left, right), scope=scope)
            case Subscript():
                return self.invalid_application(node, scope=scope, site=site)
            case Name() | Attribute():
                return self.invalid_name(node, scope=scope, site=site)
            case _:
                return unparse(node)

    def invalid_fields(
        self,
        node: ClassDef,
        *,
        scope: Scope,
    ) -> Iterator[InvalidField]:
        all_fields = FrozenList.of(
            declared
            for ancestor in self.ancestors(ClassScope(node=node, scope=scope))
            for declared in self.definitions.declared_fields(ancestor)
        )
        fields = FrozenOrderedDict.of_pairs(
            (declared.name, declared) for declared in reversed(all_fields)
        )
        for declared in reversed(fields.values()):
            if invalid := self.invalid(
                declared.annotation,
                scope=declared.scope,
                site=AnnotationSite.FIELD,
            ):
                yield InvalidField(
                    place=declared.place, name=declared.name, annotation=invalid
                )


def findings(
    tree: Module,
    *,
    kinds: SymbolKinds,
    decorators: OrderedSet[str] = NO_DECORATORS,
) -> Iterator[Finding]:
    definitions = RecordDefinitions(
        kinds=kinds, decorators=RECORD_DECORATORS | decorators
    )
    records = Records(definitions=definitions)
    for node in walk(tree):
        match node:
            case ClassDef() if (
                owner := kinds.declared(node)
            ) and definitions.decorated(node, owner=owner):
                pass
            case _:
                continue
        scope = Scope(owner=owner, seen=FrozenOrderedSet(owner))
        for invalid in records.invalid_fields(node, scope=scope):
            yield guided_finding(
                invalid.place,
                rule=RECORD_FIELD_VALUE_TYPE,
                message=f"Record field `{owner.name}.{invalid.name}` holds `{invalid.annotation}`, which is outside the record value types",
                guide=FIELD_GUIDANCE,
            )
