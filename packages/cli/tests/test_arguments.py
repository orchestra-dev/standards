from dataclasses import field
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


@final
@record
class Sync:
    command: Literal["sync"]
    remote: Annotated[str, Positional()] = "origin"


@final
@record
class Publish:
    command: Annotated[Literal["publish"], Help(text="publish a plan")]
    plan: Annotated[Path, Positional()]
    pr: Annotated[int | None, Help(exclusive="scope")] = None
    promote: Annotated[int | None, Help(exclusive="scope")] = None
    merge_plan: Path | None = None


type Action = Sync | Publish


@final
@record
class Notes:
    command: Annotated[Literal["notes"], Help(text="share metadata")]
    action: Action


@final
@record
class Inspect:
    command: Literal["inspect"]
    repo: str = "local"


@final
@record
class Request:
    task: Notes | Inspect
    repo: Annotated[str, Help(text="repository root")] = "."


def test_global_options_and_nested_commands_decode_as_one_record() -> None:
    parser = build(Request, program="demo")
    assert parser.parse(("notes", "sync")) == Request(
        task=Notes(command="notes", action=Sync(command="sync")),
    )
    assert parser.parse((
        "--repo",
        "one",
        "notes",
        "sync",
        "backup",
    )) == Request(
        repo="one",
        task=Notes(
            command="notes", action=Sync(command="sync", remote="backup")
        ),
    )
    publish = Publish(command="publish", plan=Path("plan"), pr=0)
    assert parser.parse(("notes", "publish", "plan", "--pr", "0")) == Request(
        task=Notes(command="notes", action=publish)
    )
    promoted = Publish(
        command="publish",
        plan=Path("plan"),
        promote=19,
        merge_plan=Path("merged"),
    )
    assert parser.parse((
        "notes",
        "publish",
        "plan",
        "--promote",
        "19",
        "--merge-plan",
        "merged",
    )) == Request(task=Notes(command="notes", action=promoted))


def test_parent_and_child_options_have_independent_destinations() -> None:
    parser = build(Request, program="demo")
    explicit = parser.parse(("--repo", "one", "inspect", "--repo", "two"))
    assert explicit.repo == "one"
    assert explicit.task == Inspect(command="inspect", repo="two")
    defaulted = parser.parse(("--repo", "one", "inspect"))
    assert defaulted.repo == "one"
    assert defaulted.task == Inspect(command="inspect")


@pytest.mark.parametrize(
    "words",
    FrozenList((
        "",
        "notes",
        "notes missing",
        "notes sync a b",
        "notes publish",
        "notes publish plan --pr wrong",
        "notes publish plan --pr 4 --promote 4",
        "notes sync --repo late",
    )),
)
def test_incomplete_or_conflicting_commands_print_usage(
    words: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build(Request, program="demo")
    with pytest.raises(SystemExit) as stopped:
        _ = parser.parse(words.split())
    assert stopped.value.code == 2
    assert "usage: demo" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("words", "phrase"),
    FrozenList((
        ("--help", "repository root"),
        ("--help", "share metadata"),
        ("notes --help", "publish a plan"),
        ("notes publish --help", "[--pr PR | --promote PROMOTE]"),
        ("notes sync --help", "[remote]"),
    )),
)
def test_help_follows_the_selected_command(
    words: str,
    phrase: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build(Request, program="demo")
    with pytest.raises(SystemExit) as stopped:
        _ = parser.parse(words.split())
    assert stopped.value.code == 0
    assert phrase in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize(
    ("words", "tag"), FrozenList((("", "command"), ("notes", "action")))
)
def test_missing_commands_name_the_public_selection(
    words: str,
    tag: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build(Request, program="demo")
    with pytest.raises(SystemExit):
        _ = parser.parse(words.split())
    assert f"required: {tag}" in capsys.readouterr().err


@final
@record
class Nested:
    action: Notes


@final
@record
class TwoChildren:
    primary: Action
    task: Notes


@final
@record
class Untagged:
    action: Files


@final
@record
class Recursive:
    command: Literal["loop"]
    task: Recursive


@final
@record
class InvalidGroup:
    first: Annotated[int, Help(exclusive="scope")]
    second: Annotated[int | None, Help(exclusive="scope")] = None


@final
@record
class OneOption:
    pr: Annotated[int | None, Help(exclusive="scope")] = None


@final
@record
class Ambiguous:
    inputs: Annotated[FrozenList[str], Positional()]
    task: Notes | Inspect


def test_a_single_tagged_child_still_selects_its_command() -> None:
    parser = build(Nested, program="demo")
    assert parser.parse(("notes", "sync")) == Nested(
        action=Notes(command="notes", action=Sync(command="sync"))
    )


def test_refuse_ambiguous_or_recursive_grammars_during_construction() -> None:
    with pytest.raises(TypeError, match="subcommand"):
        _ = build(TwoChildren, program="demo")
    with pytest.raises(TypeError, match="command"):
        _ = build(Untagged, program="demo")
    with pytest.raises(TypeError, match="recursive"):
        _ = build(Recursive, program="demo")
    with pytest.raises(TypeError, match="exclusive"):
        _ = build(InvalidGroup, program="demo")
    with pytest.raises(TypeError, match="scope"):
        _ = build(OneOption, program="demo")
    with pytest.raises(TypeError, match="positional"):
        _ = build(Ambiguous, program="demo")


@final
@record
class HiddenTag:
    command: Literal["hidden"] = field(default="hidden", init=False)


@final
@record
class Dispatch:
    command: Literal["dispatch"]
    project: Annotated[str, Positional()]
    action: Action


@final
@record
class Aliased:
    command: Literal["copy"]
    project: Annotated[str, Positional()]
    action: Action


def test_required_positionals_and_shared_subcommands_are_scoped_to_the_parent() -> (
    None
):
    parser = build(Dispatch | Aliased, program="demo")
    action = Sync(command="sync", remote="other")
    assert parser.parse(("dispatch", "one", "sync", "other")) == Dispatch(
        command="dispatch", project="one", action=action
    )
    assert parser.parse(("copy", "two", "sync")) == Aliased(
        command="copy", project="two", action=Sync(command="sync")
    )


def test_command_tag_must_be_an_initializer_field() -> None:
    with pytest.raises(TypeError, match="initializer"):
        _ = build(HiddenTag, program="demo")
