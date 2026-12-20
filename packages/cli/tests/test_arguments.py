from enum import Enum, auto
from pathlib import Path
from typing import Annotated, Literal, final

import pytest
from std.collections import FrozenList
from std.record import record

from standards_cli.arguments import build
from standards_cli.schema import Flag, Help, Positional


class Output(Enum):
    SUMMARY = auto()
    DETAIL = auto()


@final
@record
class Impact:
    command: Annotated[Literal["impact"], Help(text="find affected symbols")]
    symbols: Annotated[
        FrozenList[str], Positional(text="symbols to change", metavar="SYMBOL")
    ]
    max_depth: Annotated[int | None, Help(text="maximum hops", short="-d")] = (
        None
    )
    tags: FrozenList[str] = FrozenList[str]()
    output: Annotated[
        Output | None,
        Flag(spelling="--summary", value=Output.SUMMARY),
        Flag(spelling="--detail", value=Output.DETAIL),
    ] = None


@final
@record
class Show:
    command: Literal["show"]
    project: Annotated[Path, Positional()]
    style: Annotated[
        Literal["full", "brief"], Flag(spelling="--brief", value="brief")
    ] = "full"
    limit: int = 5


type Commands = Impact | Show


def test_typed_subcommands_distinguish_omission_and_repetition() -> None:
    parser = build(Commands, program="demo")
    absent = parser.parse(("impact", "size", "read"))
    assert isinstance(absent, Impact)
    assert type(absent.tags) is FrozenList
    assert not absent.tags
    assert absent == Impact(
        command="impact", symbols=FrozenList(("size", "read"))
    )
    assert parser.parse((
        "impact",
        "size",
        "-d",
        "3",
        "--tags",
        "hot",
        "--tags",
        "new",
        "--detail",
    )) == Impact(
        command="impact",
        symbols=FrozenList(("size",)),
        max_depth=3,
        tags=FrozenList(("hot", "new")),
        output=Output.DETAIL,
    )
    result = parser.parse(("impact", "read", "--max-depth", "0"))
    assert isinstance(result, Impact)
    assert result.max_depth == 0
    assert parser.parse(("show", "a", "--brief")) == Show(
        command="show", project=Path("a"), style="brief"
    )


@final
@record
class Files:
    encoding: Annotated[Literal["ascii", "utf8"], Positional()]
    folders: Annotated[FrozenList[Path], Positional()] = FrozenList[Path]()
    destination: Path | None = None


def test_one_record_without_a_tag_takes_only_its_own_arguments() -> None:
    parser = build(Files, program="demo")
    assert parser.parse(("ascii",)).encoding == "ascii"
    assert parser.parse(("utf8", "a", "b", "--destination", "out")) == Files(
        encoding="utf8",
        folders=FrozenList((Path("a"), Path("b"))),
        destination=Path("out"),
    )


@pytest.mark.parametrize(
    "words",
    FrozenList((
        "",
        "impact",
        "impact a --max-depth bad",
        "impact a --summary --detail",
        "show a --b",
        "show",
        "unknown",
    )),
)
def test_usage_errors_exit_two(
    words: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = build(Impact | Show, program="demo").parse(words.split())
    assert stopped.value.code == 2
    assert "usage: demo" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("words", "phrase"),
    FrozenList((
        ("--help", "find affected symbols"),
        ("impact --help", "maximum hops"),
        ("impact --help", "SYMBOL"),
    )),
)
def test_help_belongs_to_the_declaration(
    words: str,
    phrase: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = build(Commands, program="demo").parse(words.split())
    assert stopped.value.code == 0
    assert phrase in capsys.readouterr().out


@final
@record
class Duplicate:
    command: Literal["show"]


@final
@record
class MissingTag:
    command: str


@final
@record
class BadSwitch:
    mode: Annotated[
        Literal["one", "two"], Flag(spelling="--three", value="three")
    ] = "one"


@final
@record
class Unclear:
    first: Annotated[FrozenList[str], Positional()]
    second: Annotated[FrozenList[str], Positional()]


@final
@record
class Unsupported:
    tags: FrozenList[float]


def test_refuse_invalid_grammars_before_parsing() -> None:
    with pytest.raises(TypeError, match="literal"):
        _ = build(MissingTag, program="demo")
    with pytest.raises(TypeError, match="show"):
        _ = build(Show | Duplicate, program="demo")
    with pytest.raises(TypeError, match="command"):
        _ = build(Show | Files, program="demo")
    with pytest.raises(TypeError, match="mode"):
        _ = build(BadSwitch, program="demo")
    with pytest.raises(TypeError, match="second"):
        _ = build(Unclear, program="demo")
    with pytest.raises(TypeError, match="tags"):
        _ = build(Unsupported, program="demo")
    with pytest.raises(TypeError, match="frozen"):
        _ = build(int, program="demo")
