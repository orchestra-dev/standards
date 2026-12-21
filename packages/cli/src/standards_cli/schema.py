from typing import Literal, assert_never, final
lazy from collections.abc import Iterator
lazy from enum import Enum

from std.collections import FrozenList
from std.record import record
from std.schema import kebab


@final
@record
class Help:
    text: str = ""
    short: str | None = None
    exclusive: str | None = None
    metavar: str | None = None


@final
@record
class Positional:
    text: str = ""
    metavar: str | None = None


@final
@record
class Flag:
    spelling: str
    value: str | Enum
    text: str = ""


@final
@record
class Flags:
    entries: FrozenList[Flag]


type Style = Help | Positional | Flags
type Arity = Literal["one", "optional", "many", "some"]


@final
@record
class Tag:
    name: str
    help: str


@final
@record
class Parameter:
    name: str
    style: Style
    arity: Arity
    choices: FrozenList[str]

    @property
    def action(self) -> Literal["append", "store"]:
        return "append" if self.arity in {"many", "some"} else "store"

    @property
    def metavar(self) -> str | None:
        match self.style:
            case Positional(metavar=name) | Help(metavar=name) if (
                name or self.choices
            ):
                return name
            case Positional():
                return self.name
            case Help():
                return self.name.upper()
            case _:
                return None

    @property
    def labels(self) -> Iterator[str]:
        match self.style:
            case Positional():
                return
            case Flags(entries=flags):
                yield from (flag.spelling for flag in flags)
            case Help(short=alias):
                yield f"--{kebab(self.name)}"
                if alias:
                    yield alias
            case _:
                assert_never(self.style)

    @property
    def problem(self) -> str | None:
        match self.style:
            case Help(short=str() as short) if not (
                len(short) == len("-d")
                and short.startswith("-")
                and short[1:].isalpha()
            ):
                return "Use a single-letter alias such as -d"
            case Flags(entries=entries) if any(
                not flag.spelling.startswith("--")
                or not flag.spelling[2:]
                or any(
                    letter.isspace() or letter == "="
                    for letter in flag.spelling
                )
                for flag in entries
            ):
                return "Use long flag spellings such as --summary"
            case _:
                return None
