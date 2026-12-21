from annotationlib import Format
from dataclasses import MISSING, fields, is_dataclass
from enum import Enum
from itertools import pairwise
from pathlib import Path
from types import NoneType, UnionType
from typing import (
    Annotated,
    Literal,
    TypeAliasType,
    final,
    get_args,
    get_origin,
    get_type_hints,
)
lazy from collections.abc import Callable, Iterator
lazy from dataclasses import Field

from std.collections import FrozenList, FrozenOrderedDict, duplicates, tally
from std.record import stateful
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_cli.schema import Flag, Flags, Help, Parameter, Positional, Tag
lazy from standards_cli.schema import Style


@final
@stateful
class Argument:
    field: Parameter
    convert: Callable[[str], object]
    default: object


@final
@stateful
class Child:
    name: str
    choices: FrozenList[Command]

    def prefix(self, parent: str) -> str:
        return f"{parent}{self.name}:"


@final
@stateful
class Command:
    tag: Tag | None
    arguments: FrozenList[Argument]
    child: Child | None


@final
@stateful
class Annotation:
    form: object
    metadata: FrozenList[object]


def arguments(form: object) -> FrozenList[object]:
    return FrozenList(get_args(form))


def underlying(form: object) -> object:
    match form:
        case TypeAliasType():
            evaluate: Callable[[Format], object] = form.evaluate_value
            return evaluate(Format.VALUE)
        case _:
            return form


def annotation(form: object) -> Annotation:
    resolved = underlying(form)
    if get_origin(resolved) is Annotated:
        inner, *metadata = arguments(resolved)
        return Annotation(form=underlying(inner), metadata=FrozenList(metadata))
    return Annotation(form=resolved, metadata=FrozenList())


def invalid(name: str, *, reason: str) -> TypeError:
    return TypeError(f"Invalid command field {name}. {reason}")


def style_of(hint: Annotation, *, name: str) -> Style:
    match hint.metadata:
        case []:
            return Help()
        case [Help() | Positional() as style]:
            return style
        case [Flag(), *_] as items if all(
            isinstance(item, Flag) for item in items
        ):
            return Flags(
                entries=FrozenList(
                    item for item in items if isinstance(item, Flag)
                )
            )
        case _:
            raise invalid(
                name, reason="Use a positional, option help or named flags"
            )


def scalar_form(form: object) -> object:
    if get_origin(form) is UnionType:
        match arguments(form):
            case [first, second] if second is NoneType:
                return underlying(first)
            case [first, second] if first is NoneType:
                return underlying(second)
            case _:
                return form
    return form


def literals(form: object) -> Iterator[str]:
    if get_origin(form) is Literal:
        for value in arguments(form):
            match value:
                case str():
                    yield value
                case _:
                    message = "Command choices must be strings"
                    raise TypeError(message)


def tag_of(hint: Annotation) -> Tag:
    match FrozenList(literals(hint.form)), style_of(hint, name="command"):
        case [name], Help(
            text=text, short=None, metavar=None, exclusive=None
        ) if name and not name.startswith("-") and name.split() == [name]:
            return Tag(name=name, help=text)
        case _:
            issue = invalid(
                "command", reason="Declare one literal command name"
            )
            raise issue


def converter(form: object, *, name: str) -> Callable[[str], object]:
    if form is str or get_origin(form) is Literal:
        return str
    match form:
        case _ if form is int:
            return int
        case _ if form is Path:
            return Path
        case _:
            pass
    raise invalid(
        name, reason="Use str, int, Path, string literals or named flags"
    )


def supported(value: object, *, form: object) -> bool:
    if get_origin(form) is Literal:
        return isinstance(value, str) and value in literals(form)
    return (
        isinstance(form, type)
        and isinstance(value, form)
        and type(value) is not bool
    )


def accepted(default: object, *, form: object) -> bool:
    match default:
        case _ if default is MISSING:
            return True
        case None:
            return form is not scalar_form(form)
        case FrozenList() if get_origin(form) is FrozenList:
            (item,) = arguments(form)
            return all(supported(entry, form=item) for entry in default)
        case _:
            return supported(default, form=scalar_form(form))


def flag_type(form: object) -> bool:
    return get_origin(form) is Literal or (
        isinstance(form, type) and issubclass(form, Enum)
    )


def parameter(name: str, *, hint: Annotation, default: object) -> Argument:
    if not accepted(default, form=hint.form):
        raise invalid(name, reason="The default must match its annotation")
    style = style_of(hint, name=name)
    form = scalar_form(hint.form)
    optional = default is not MISSING
    match style:
        case Help(exclusive=str() as group) if (
            not group.strip() or default is not None
        ):
            raise invalid(
                name,
                reason="An exclusive option needs a group name and a None default",
            )
        case Flags(entries=flags):
            if not flag_type(form) or not all(
                supported(flag.value, form=form) for flag in flags
            ):
                raise invalid(
                    name,
                    reason="Flag values must belong to the field's enum or literal choices",
                )
            field = Parameter(
                name=name,
                style=style,
                arity="optional" if optional else "one",
                choices=FrozenList(),
            )
            return Argument(field=field, default=default, convert=str)
        case _:
            pass
    if get_origin(form) is FrozenList:
        (element,) = arguments(form)
        field = Parameter(
            name=name,
            style=style,
            arity="many" if optional else "some",
            choices=FrozenList(literals(element)),
        )
        return Argument(
            field=field, default=default, convert=converter(element, name=name)
        )
    field = Parameter(
        name=name,
        style=style,
        arity="optional" if optional else "one",
        choices=FrozenList(literals(form)),
    )
    return Argument(
        field=field, default=default, convert=converter(form, name=name)
    )


def exclusive(argument: Argument) -> str | None:
    match argument.field.style:
        case Help(exclusive=group):
            return group
        case _:
            return None


def checked(parameters: OrderedSequence[Argument]) -> None:
    labels = (
        "-h",
        "--help",
        *(label for item in parameters for label in item.field.labels),
    )
    if repeated := duplicates(labels):
        message = f"Repeated spelling {', '.join(repeated)}"
        raise TypeError(message)
    for item in parameters:
        if problem := item.field.problem:
            raise invalid(item.field.name, reason=problem)
    checked_groups(parameters)
    checked_positionals(parameters)


def checked_groups(parameters: OrderedSequence[Argument]) -> None:
    for group, size in tally(map(exclusive, parameters)).items():
        if group is not None and size == 1:
            raise invalid(
                group, reason="An exclusive group needs at least two options"
            )


def checked_positionals(parameters: OrderedSequence[Argument]) -> None:
    positionals = (
        item.field
        for item in parameters
        if isinstance(item.field.style, Positional)
    )
    for previous, current in pairwise(positionals):
        if previous.arity != "one":
            raise invalid(
                current.name,
                reason="Only the last positional may be optional or repeated",
            )


def variants(form: object) -> FrozenList[object]:
    resolved = underlying(form)
    if get_origin(resolved) is UnionType:
        return arguments(resolved)
    return FrozenList((resolved,))


def declared(
    item: Field[object],
    *,
    form: object,
    parents: OrderedSequence[object],
) -> Argument | Child:
    hint = annotation(form)
    if not any(is_dataclass(form) for form in variants(hint.form)):
        return parameter(item.name, hint=hint, default=item.default)
    if hint.metadata or item.default is not MISSING:
        raise invalid(
            item.name,
            reason="A subcommand field is required and uses its own tags",
        )
    return Child(name=item.name, choices=commands(hint.form, parents=parents))


def child_of(declarations: OrderedSequence[Argument | Child]) -> Child | None:
    match FrozenList(item for item in declarations if isinstance(item, Child)):
        case []:
            return None
        case [child]:
            return child
        case _:
            message = "Declare only one subcommand field per record"
            raise TypeError(message)


def checked_fields(members: OrderedSequence[Field[object]]) -> None:
    for item in members:
        if not item.init or item.default_factory is not MISSING:
            raise invalid(
                item.name,
                reason="Use an initializer field with a fixed default or no default",
            )


def command(variant: object, *, parents: OrderedSequence[object]) -> Command:
    match variant:
        case type(__dataclass_params__=object(frozen=True)) if is_dataclass(
            variant
        ):
            pass
        case _:
            message = "Declare command options on a frozen command record"
            raise TypeError(message)
    if variant in parents:
        message = "A recursive subcommand cannot finish parsing"
        raise TypeError(message)
    hints: OrderedMapping[str, object] = FrozenOrderedDict.of(
        get_type_hints(variant, include_extras=True)
    )
    members: OrderedSequence[Field[object]] = FrozenList(fields(variant))
    checked_fields(members)
    tag = hints.get("command")
    path = FrozenList((*parents, variant))
    declarations = FrozenList(
        declared(item, form=hints.get(item.name), parents=path)
        for item in members
        if item.name != "command"
    )
    child = child_of(declarations)
    parameters = FrozenList(
        field for field in declarations if isinstance(field, Argument)
    )
    checked(parameters)
    if child and any(
        isinstance(arg.field.style, Positional) and arg.field.arity != "one"
        for arg in parameters
    ):
        raise invalid(
            child.name,
            reason="An optional or repeated positional cannot precede a subcommand",
        )
    return Command(
        tag=tag_of(annotation(tag)) if tag is not None else None,
        arguments=parameters,
        child=child,
    )


def commands(
    spec: object,
    *,
    parents: OrderedSequence[object],
) -> FrozenList[Command]:
    records = FrozenList(
        command(variant, parents=parents) for variant in variants(spec)
    )
    if not parents and len(records) == 1:
        return records
    names = FrozenList(
        item.tag.name for item in records if item.tag is not None
    )
    if len(names) != len(records):
        message = "Each subcommand needs a literal command field"
        raise TypeError(message)
    if repeated := duplicates(names):
        message = f"Repeated command {', '.join(repeated)}"
        raise TypeError(message)
    return records
