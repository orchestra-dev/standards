from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from std.collections import FrozenList
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules import collection_pipeline, std_chains
from standards_python.rules.source import dotted

HEADER: Final = """from std.effect import collected as gather, do as flow, Effect
import std.result as result
from std.codec import Json as Format
from std.collections import OrderedSequence

def read(path: str) -> Effect[str, ValueError]: ...

@flow
def check(paths: OrderedSequence[str]):
"""
READ: Final = "    texts = yield from gather(map(read, paths), at_once=1)\n"
PARSE: Final = "    return (yield from result.collected(map(Format.parse, sorted(texts))))\n"


def messages(code: str) -> Iterator[str]:
    tree = parse(code)
    kinds = indexed(tree, PurePosixPath("shop.py"), root=Path.cwd())
    return (
        finding.message
        for finding in collection_pipeline.findings(tree, kinds=kinds)
    )


def test_a_collection_step_keeps_the_sort_between_reading_and_decoding() -> (
    None
):
    read, decode = messages(HEADER + READ + PARSE)
    assert "Ok(paths) >> each(read, at_once=1)" in read
    assert "Ok(sorted(texts)) >> each(decode(Format), at_once=1)" in decode
    assert "unread" in read


@pytest.mark.parametrize(
    ("options", "expected"),
    FrozenList((
        ("", "at_once=None"),
        (", at_once=None", "at_once=None"),
        (", spaced=interval", "spaced=interval, at_once=None"),
        (", at_once=4, spaced=0.5", "at_once=4, spaced=0.5"),
        (", spaced=interval, at_once=limit", "spaced=interval, at_once=limit"),
    )),
)
def test_the_remedy_keeps_the_schedule_visible(
    options: str,
    expected: str,
) -> None:
    (message,) = messages(HEADER + READ.replace(", at_once=1", options))
    assert f"each(read, {expected})" in message
    if "None" in expected:
        assert "unbounded" in message


def test_a_one_shot_iterator_gets_a_warning_about_early_failure() -> None:
    stream = HEADER.replace(
        "from std.collections import OrderedSequence",
        "from collections.abc import Iterator as OrderedSequence",
    )
    (message,) = messages(stream + READ)
    assert "at_once=1" in message
    assert "unread" in message


def test_a_decorated_effect_generator_is_an_operation() -> None:
    flow = HEADER.replace("Effect", "Steps").replace(
        "def read(", "@flow\ndef read("
    )
    (message,) = messages(flow + READ)
    assert "each(read, at_once=1)" in message


def test_an_async_effect_is_only_an_operation_for_the_effect_collector() -> (
    None
):
    program = (
        HEADER
        .replace("Effect", "effect")
        .replace("effect[str, ValueError]", "result.Ok[str]")
        .replace("def read(", "@effect\nasync def read(")
    )
    (message,) = messages(program + READ)
    assert "each(read, at_once=1)" in message
    eager = READ.replace("gather(", "result.collected(").replace(
        ", at_once=1", ""
    )
    assert not FrozenList(messages(program + eager))


def test_a_single_forwarding_generator_is_a_map() -> None:
    (message,) = messages(
        HEADER + READ.replace("map(read, paths)", "(read(p) for p in paths)")
    )
    assert "each(read, at_once=1)" in message


@pytest.mark.parametrize(
    "code",
    FrozenList((
        HEADER.replace("@flow", "@result.do") + READ,
        HEADER.replace("@flow", "") + READ,
        HEADER.replace("std.effect", "project.effect") + READ,
        HEADER.replace("OrderedSequence[str]", "object") + READ,
        HEADER.replace("paths: OrderedSequence[str]", "paths") + READ,
        HEADER.replace("Effect[str, ValueError]", "str") + READ,
        HEADER.replace("def read(", "async def read(") + READ,
        HEADER.replace("Effect", "Steps") + READ,
        HEADER.replace("Effect", "Steps").replace(
            "def read(", "@unknown\ndef read("
        )
        + READ,
        HEADER
        + PARSE.replace("sorted(texts)", "paths").replace(
            "paths))", "paths), at_once=1)"
        ),
        HEADER + "    map = custom\n" + READ,
        HEADER + "    gather = custom\n" + READ,
        HEADER + "    read = custom\n" + READ,
        HEADER
        + "    Format = custom\n"
        + PARSE.replace("sorted(texts)", "paths"),
        HEADER + READ.replace("map(read, paths)", "paths"),
        HEADER + READ.replace("map(read, paths)", "map(read, paths, paths)"),
        HEADER
        + READ.replace("map(read, paths)", "(read(p) for p in paths if p)"),
        HEADER
        + READ.replace("map(read, paths)", "(read(p.name) for p in paths)"),
        HEADER
        + READ.replace(
            "map(read, paths)", "(read(p) for group in paths for p in group)"
        ),
        HEADER + READ.replace("map(read, paths)", "map(other, paths)"),
        HEADER + READ.replace("map(read, paths)", "map(read, unknown)"),
        HEADER + READ.replace("at_once=1", "**options"),
        HEADER + "    def nested():\n    " + READ,
        HEADER + "    return (yield from (paths >> stream ^ collect()))\n",
    )),
)
def test_only_a_known_one_to_one_effect_pipeline_gets_guidance(
    code: str,
) -> None:
    assert not FrozenList(messages(code))


@pytest.mark.parametrize(
    ("module", "expected"),
    FrozenList((
        ("std.stream", ("counted",)),
        ("std.effect", ()),
        ("other", ()),
    )),
)
def test_each_is_a_stream_pipeline_constructor(
    module: str,
    expected: OrderedSequence[str],
) -> None:
    code = (
        f"from {module} import each as stage\npipe = stage(read) >> counted\n"
    )
    tree = parse(code)
    file = PurePosixPath("shop.py")
    kinds = indexed(tree, file, root=Path.cwd())
    assert (
        FrozenList(
            dotted(step)
            for step in std_chains.chain_uses(tree, kinds=kinds, file=file)
        )
        == expected
    )
