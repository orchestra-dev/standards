from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Finding
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.symbol_rules import run

RULE: Final = "nested-calls"
FILE: Final = PurePosixPath("consumer.py")


def violations(
    code: str,
    *,
    root: Path | None = None,
    exceptions: str = "",
) -> OrderedSequence[Finding]:
    project = root or Path.cwd()
    result = run(
        project,
        sources=FrozenOrderedDict.of({FILE: code}),
        exceptions=load(exceptions),
        index=partial(indexed, root=project),
    )
    return FrozenList.of(
        found for found in result.findings if found.rule == RULE
    )


def test_both_runtime_entry_and_the_worker_arguments_hide_operations() -> None:
    code = """\
from asyncio import to_thread
from std.effect import effect
from std.result import Ok, value

@effect
async def _absent(paths):
    return Ok(await to_thread(all, map(_missing, paths)))

def paths_absent(root, paths):
    return value(run(_absent(_paths(root, paths).values())))
"""
    worker, entry_point = violations(code)
    assert worker.line == 7
    assert entry_point.line == 10
    assert "map → to_thread → Ok" in worker.message
    assert "values → _absent → run → value" in entry_point.message
    assert "pipeline" in entry_point.message
    assert ">>" in entry_point.message


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        "show(sort(read(source)))",
        "show(sort(read(decode(source))))",
        "show(result=sort(items=read(source)))",
        "show((result := sort(read(source))))",
        "show(*sort(read(source)))",
        "show(**sort(read(source)))",
        "show(sort(read(source).name))",
        "show(sort(read(source)[0]))",
        "ui.show(await table.sort(reader.load(source)))",
        "show((yield from sort(read(source))))",
        "show(left(value), right(fetch(value)))",
        "show(pack[Kind](read(source)))",
        "Outer(Middle(Inner(value)))",
    ),
)
def test_a_deep_argument_has_one_diagnostic(expression: str) -> None:
    [found] = violations("def make():\n    return " + expression)
    assert found.line == 2


@pytest.mark.parametrize(
    "expression",
    FrozenList(
        "show(sort(source))",
        "show(left(value), right(value))",
        "show(source.read().strip().split())",
        "show(step(x) for x in values())",
        "show(callback=lambda: first(second(value)))",
        "show(first() >> second >> last)",
        "show(await read(source))",
    ),
)
def test_ordinary_argument_lists_and_separate_computations_are_valid(
    expression: str,
) -> None:
    assert not violations("def make():\n    return " + expression)


RECORDS: Final = """\
from std.record import record as data
from dataclasses import dataclass
from typing import NamedTuple, NewType, TypedDict

Text = NewType("Text", str)

@data
class Verdict:
    status: Failed

@dataclass(frozen=True)
class Failed:
    reason: Reason

class Reason(NamedTuple):
    text: str

class Report(TypedDict):
    verdict: Verdict
"""


def test_plain_data_can_nest_across_aliases_and_imported_modules(
    tmp_path: Path,
) -> None:
    write(tmp_path, files=FrozenOrderedDict.of({"values.py": RECORDS}))
    code = (
        "import values as v\n"
        "from values import Failed as Failure\n"
        "out = v.Report(verdict=v.Verdict(status=Failure(v.Reason(v.Text(message)))))\n"
    )
    assert not violations(code, root=tmp_path)


def test_a_record_adds_no_operation_and_cannot_hide_an_inner_pipeline() -> None:
    assert not violations(RECORDS + "v = emit(Reason(normalize(message)))\n")
    [found] = violations(
        RECORDS + "v = emit(Reason(normalize(load(source))))\n"
    )
    assert "normalize" in found.message


def test_the_fields_of_a_record_change_add_no_operation() -> None:
    change = "from std.record import amend, to\n"
    assert not violations(
        RECORDS
        + change
        + "v = amend(old, to(Reason, text=normalize(message)))\n"
    )
    [found] = violations(
        RECORDS
        + change
        + "v = amend(old, to(Reason, text=normalize(load(source))))\n"
    )
    assert "load → normalize → amend" in found.message


def test_the_items_of_a_collection_are_listed_side_by_side() -> None:
    header = "from std.collections import FrozenList as Items\n"
    listed = "saved(Items(parsed(one), parsed(two)))\n"
    assert not violations(header + listed)
    deep = "saved(Items(stored(parsed(read(one)))))\n"
    [found] = violations(header + deep)
    assert "read → parsed → stored" in found.message
    assert "Items" not in found.message
    [read] = violations(header + "saved(Items.of(parsed(rows)))\n")
    assert "parsed → Items.of → saved" in read.message


def test_a_shadowed_record_and_a_custom_initializer_are_operations() -> None:
    code = (
        RECORDS
        + """\
def render(Reason):
    return emit(Reason(normalize(message)))

@dataclass
class Checked:
    def __post_init__(self):
        validate(self)

output = emit(Checked(normalize(message)))
"""
    )
    first, second = violations(code)
    assert first.line is not None
    assert second.line is not None
    assert first.line < second.line


def test_an_exception_belongs_to_the_enclosing_function() -> None:
    code = (
        "def first():\n    return a(b(c(x)))\n"
        "def second():\n    return a(b(c(y)))\n"
    )
    exceptions = entry("consumer.py", rule=RULE) + 'names = ["first"]\n'
    [found] = violations(code, exceptions=exceptions)
    assert found.line == 4


def test_one_diagnostic_lists_all_deep_arguments_in_execution_order() -> None:
    [found] = violations(
        "output = combine(clean(read(path)), level(), other=format_staged(sort(load(xs))))\n"
    )
    assert "read → clean → combine" in found.message
    assert "load → sort → format_staged → combine" in found.message
    assert "level" not in found.message


def test_data_arguments_do_not_duplicate_a_shared_operation_path() -> None:
    [found] = violations(
        RECORDS + "out = emit(clean(read(Reason(key), Reason(name))))\n"
    )
    assert found.message.count("read → clean → emit") == 1
