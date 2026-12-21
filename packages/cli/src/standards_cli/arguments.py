from argparse import SUPPRESS, ArgumentParser
from dataclasses import MISSING
from operator import attrgetter
from typing import Final, assert_never, final
lazy from argparse import Namespace
lazy from collections.abc import Callable, Iterable, Iterator
lazy from typing import TypeForm

from std.codec import decode
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
from std.result import Ok
from std.runtime import run
lazy from std.collections import OrderedSequence

from standards_cli.declarations import Command, commands, exclusive
from standards_cli.schema import Flags, Help, Positional
lazy from standards_cli.declarations import Argument

ROOT: Final = ":"


def positional(
    parser: ArgumentParser,
    *,
    argument: Argument,
    style: Positional,
    destination: str,
) -> None:
    field = argument.field
    count = FrozenOrderedDict.of({
        "one": None,
        "optional": "?",
        "many": "*",
        "some": "+",
    })
    _ = parser.add_argument(
        destination,
        type=argument.convert,
        metavar=field.metavar,
        help=style.text,
        nargs=count.get(field.arity),
        choices=field.choices or None,
        default=SUPPRESS,
    )


def configured(
    parser: ArgumentParser,
    *,
    command: Command,
    prefix: str,
) -> None:
    parser.set_defaults(**FrozenOrderedDict.of({prefix: command}))
    groups = FrozenOrderedDict(
        (name, parser.add_mutually_exclusive_group())
        for name in FrozenOrderedSet(map(exclusive, command.arguments))
        if name is not None
    )
    for argument in command.arguments:
        field = argument.field
        destination = prefix + field.name
        match style := field.style:
            case Positional():
                positional(
                    parser,
                    argument=argument,
                    style=style,
                    destination=destination,
                )
            case Help(exclusive=group):
                owner = (
                    groups.get(group, parser) if group is not None else parser
                )
                _ = owner.add_argument(
                    *field.labels,
                    dest=destination,
                    type=argument.convert,
                    help=style.text,
                    metavar=field.metavar,
                    action=field.action,
                    required=field.arity in {"one", "some"},
                    choices=field.choices or None,
                    default=SUPPRESS,
                )
            case Flags():
                flags(
                    parser,
                    argument=argument,
                    style=style,
                    destination=destination,
                )
            case _:
                assert_never(style)
    if command.child is None:
        return
    child = command.child
    routes(
        parser,
        records=child.choices,
        prefix=child.prefix(prefix),
        selector=child.name if command.tag else "command",
    )


def flags(
    parser: ArgumentParser,
    *,
    argument: Argument,
    style: Flags,
    destination: str,
) -> None:
    field = argument.field
    group = parser.add_mutually_exclusive_group(required=field.arity == "one")
    for flag in style.entries:
        _ = group.add_argument(
            flag.spelling,
            dest=destination,
            help=flag.text,
            action="store_const",
            const=flag.value,
            default=SUPPRESS,
        )


def routes(
    parser: ArgumentParser,
    *,
    records: OrderedSequence[Command],
    prefix: str,
    selector: str,
) -> None:
    match records:
        case [single] if single.tag is None:
            configured(parser, command=single, prefix=prefix)
        case _:
            sub = parser.add_subparsers(dest=selector, required=True)
            for command in records:
                if tag := command.tag:
                    configured(
                        sub.add_parser(
                            tag.name, help=tag.help, allow_abbrev=False
                        ),
                        command=command,
                        prefix=prefix,
                    )


def member(name: str) -> Callable[[Namespace], object]:
    return attrgetter(name)


def fields_of(
    namespace: Namespace,
    *,
    prefix: str,
) -> Iterator[tuple[str, object]]:
    match member(prefix)(namespace):
        case Command() as command:
            pass
        case _:
            message = "Expected the selected command record"
            raise TypeError(message)
    if command.tag:
        yield "command", command.tag.name
    for argument in command.arguments:
        name = argument.field.name
        destination = prefix + name
        if destination in namespace:
            yield name, member(destination)(namespace)
        elif argument.default is not MISSING:
            yield name, argument.default
    if command.child is None:
        return
    child = command.child
    children = fields_of(namespace, prefix=child.prefix(prefix))
    yield child.name, FrozenOrderedDict(children)


@final
@stateful
class Parser[T]:
    program: ArgumentParser
    schema: TypeForm[T]

    def parse(self, given: Iterable[str]) -> T:
        namespace = self.program.parse_args(FrozenList(given))
        supplied = fields_of(namespace, prefix=ROOT)
        values = FrozenOrderedDict(supplied)
        match (Ok(values) >> decode(self.schema)) > run:
            case Ok(result):
                return result
            case failure:
                return self.program.error(failure.error.message)


def build[T](
    schema: TypeForm[T],
    *,
    program: str,
    description: str = "",
) -> Parser[T]:
    parser = ArgumentParser(
        prog=program, description=description, allow_abbrev=False
    )
    records = commands(schema, parents=FrozenList())
    routes(parser, records=records, prefix=ROOT, selector="command")
    return Parser(program=parser, schema=schema)
