from argparse import SUPPRESS, ArgumentParser
from operator import attrgetter
from typing import assert_never, final
lazy from collections.abc import Iterable
lazy from typing import TypeForm

from std.codec import decode
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
from std.result import Ok
from std.runtime import run

from standards_cli.declarations import commands
from standards_cli.schema import Flags, Help, Positional
lazy from standards_cli.declarations import Argument, Command


def positional(
    parser: ArgumentParser,
    *,
    argument: Argument,
    style: Positional,
) -> None:
    field = argument.field
    count = FrozenOrderedDict.of({
        "one": None,
        "optional": "?",
        "many": "*",
        "some": "+",
    })
    _ = parser.add_argument(
        field.name,
        type=argument.convert,
        metavar=style.metavar,
        help=style.text,
        nargs=count.get(field.arity),
        choices=field.choices or None,
        default=SUPPRESS,
    )


def option(parser: ArgumentParser, *, argument: Argument, style: Help) -> None:
    field = argument.field
    _ = parser.add_argument(
        *field.labels,
        type=argument.convert,
        help=style.text,
        metavar=style.metavar,
        action="append" if field.arity in {"many", "some"} else "store",
        required=field.arity in {"one", "some"},
        choices=field.choices or None,
        default=SUPPRESS,
    )


def flags(parser: ArgumentParser, *, argument: Argument, style: Flags) -> None:
    field = argument.field
    group = parser.add_mutually_exclusive_group(required=field.arity == "one")
    for flag in style.entries:
        _ = group.add_argument(
            flag.spelling,
            dest=field.name,
            help=flag.text,
            action="store_const",
            const=flag.value,
            default=SUPPRESS,
        )


def configured(parser: ArgumentParser, *, command: Command) -> None:
    for argument in command.arguments:
        match style := argument.field.style:
            case Positional():
                positional(parser, argument=argument, style=style)
            case Help():
                option(parser, argument=argument, style=style)
            case Flags():
                flags(parser, argument=argument, style=style)
            case _:
                assert_never(style)


@final
@stateful
class Parser[T]:
    program: ArgumentParser
    schema: TypeForm[T]
    names: FrozenOrderedSet[str]
    defaults: FrozenOrderedDict[str | None, FrozenOrderedDict[str, object]]

    def parse(self, given: Iterable[str]) -> T:
        namespace = self.program.parse_args(FrozenList(given))
        values = FrozenOrderedDict[str, object](
            (name, attrgetter(name)(namespace))
            for name in self.names
            if name in namespace
        )
        match values.get("command"):
            case str() as tag:
                defaults = self.defaults.get(tag)
            case _:
                defaults = self.defaults.get(None)
        if defaults is None:
            return self.program.error("Unknown command")
        match (Ok(defaults | values) >> decode(self.schema)) > run:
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
    records = commands(schema)
    match records:
        case [single] if single.tag is None:
            configured(parser, command=single)
        case _:
            sub = parser.add_subparsers(dest="command", required=True)
            for command in records:
                tag = command.tag
                if tag is None:
                    message = "Each subcommand needs a literal command field"
                    raise TypeError(message)
                configured(
                    sub.add_parser(tag.name, help=tag.help, allow_abbrev=False),
                    command=command,
                )
    names = FrozenOrderedSet(
        argument.field.name
        for command in records
        for argument in command.arguments
    )
    return Parser(
        program=parser,
        schema=schema,
        defaults=FrozenOrderedDict(
            (record.tag.name if record.tag else None, record.defaults)
            for record in records
        ),
        names=names | FrozenOrderedSet(("command",)),
    )
