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

from std.collections import FrozenList, FrozenOrderedDict, duplicates
from std.record import stateful
lazy from std.collections import OrderedMapping, OrderedSequence

from standards_cli.schema import Flag, Flags, Help, Parameter, Positional, Tag
lazy from standards_cli.schema import Style


@final
@stateful
class Argument:
    field: Parameter
    convert: Callable[[str], object]


@final
@stateful
class Command:
    tag: Tag | None
    arguments: FrozenList[Argument]
    defaults: FrozenOrderedDict[str, object]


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
        case [name], Help(text=text, short=None, metavar=None) if (
            name and not name.startswith("-") and name.split() == [name]
        ):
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


def parameter(name: str, *, declared: object, default: object) -> Argument:
    hint = annotation(declared)
    if not accepted(default, form=hint.form):
        raise invalid(name, reason="The default must match its annotation")
    style = style_of(hint, name=name)
    form = scalar_form(hint.form)
    optional = default is not MISSING
    match style:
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
            return Argument(field=field, convert=str)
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
        return Argument(field=field, convert=converter(element, name=name))
    field = Parameter(
        name=name,
        style=style,
        arity="optional" if optional else "one",
        choices=FrozenList(literals(form)),
    )
    return Argument(field=field, convert=converter(form, name=name))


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


def command(variant: object) -> Command:
    match variant:
        case type(__dataclass_params__=object(frozen=True)) if is_dataclass(
            variant
        ):
            pass
        case _:
            message = "Declare command options on a frozen command record"
            raise TypeError(message)
    hints: OrderedMapping[str, object] = FrozenOrderedDict.of(
        get_type_hints(variant, include_extras=True)
    )
    members: OrderedSequence[Field[object]] = FrozenList(fields(variant))
    for item in members:
        if not item.init or item.default_factory is not MISSING:
            raise invalid(
                item.name,
                reason="Use an initializer field with a fixed default or no default",
            )
    tag = hints.get("command")
    parameters = FrozenList(
        parameter(
            item.name,
            declared=hints.get(item.name),
            default=item.default,
        )
        for item in members
        if item.name != "command"
    )
    checked(parameters)
    return Command(
        tag=tag_of(annotation(tag)) if tag is not None else None,
        arguments=parameters,
        defaults=FrozenOrderedDict[str, object](
            (item.name, item.default)
            for item in members
            if item.name != "command" and item.default is not MISSING
        ),
    )


def commands(spec: object) -> FrozenList[Command]:
    resolved = underlying(spec)
    if get_origin(resolved) is not UnionType:
        return FrozenList((command(resolved),))
    variants = FrozenList(command(variant) for variant in arguments(resolved))
    if repeated := duplicates(
        item.tag.name for item in variants if item.tag is not None
    ):
        message = f"Repeated command {', '.join(repeated)}"
        raise TypeError(message)
    return variants
