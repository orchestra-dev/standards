from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from std.collections import FrozenList
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.command_pipeline import findings

HEADER: Final = """from std.command import command as invoke, executed
from std.runtime import run as enter
from std.result import Err as Refused

def since(base):
    return ("git", "log", base.stdout.strip())

def history(resolve):
"""
CHAIN: Final = """    base = invoke(resolve) > enter
    if isinstance(base, Refused):
        return base
    return invoke(since(base.value)) > enter
"""


def messages(source: str) -> OrderedSequence[str]:
    tree = parse(source)
    kinds = indexed(tree, PurePosixPath("history.py"), root=Path.cwd())
    return FrozenList(item.message for item in findings(tree, kinds=kinds))


def test_the_remedy_names_the_builder_and_the_resolved_aliases() -> None:
    (message,) = messages(HEADER + CHAIN)
    assert "invoke(resolve) >> since >> invoke > enter" in message
    qualified = "from std import command as tools, runtime, result\n"
    source = (
        CHAIN
        .replace("invoke", "tools.command")
        .replace("enter", "runtime.run")
        .replace("Refused", "result.Err")
    )
    (second,) = messages(qualified + HEADER + source)
    assert (
        "tools.command(resolve) >> since >> tools.command > runtime.run"
        in second
    )


def test_a_call_form_can_forward_the_unchanged_error() -> None:
    source = CHAIN.replace(
        "invoke(resolve) > enter", "enter(invoke(resolve))"
    ).replace(
        "invoke(since(base.value)) > enter", "enter(invoke(since(base.value)))"
    )
    (message,) = messages(HEADER + source)
    assert "invoke(resolve) >> since >> invoke > enter" in message


@pytest.mark.parametrize(
    ("old", "new"),
    FrozenList((
        ("invoke(resolve)", "executed(resolve)"),
        ("invoke(since", "executed(since"),
        ("return base", "return recovered(base)"),
        ("return base", "return other"),
        ("return base", "close()\n        return base"),
        ("    if isinstance", "    publish(base)\n    if isinstance"),
        ("since(base.value)", "since(base.value, base)"),
        ("since(base.value)", "since(other.value)"),
        ("since(base.value)", "since(base.error)"),
        ("since(base.value)", "next_args"),
        ("since(base.value)", "base.prepare(base.value)"),
        ("since(base.value)", "builder()(base.value)"),
        ("since(base.value)", "since(base.value), cwd=root"),
        ("invoke(resolve) > enter", "enter(invoke(resolve), core_limit=1)"),
        (
            "invoke(resolve) > enter",
            "invoke(resolve) >> since >> invoke > enter",
        ),
        ("Refused):", "Other):"),
        ("history(resolve)", "history(resolve, enter)"),
        ("history(resolve)", "history(resolve, invoke)"),
        ("history(resolve)", "history(resolve, Refused)"),
        ("history(resolve)", "history(resolve, isinstance)"),
        ("std.command", "vendor.command"),
        ("std.runtime", "vendor.runtime"),
    )),
)
def test_recovery_cleanup_other_actions_and_shadowing_are_left_alone(
    old: str,
    new: str,
) -> None:
    assert not messages((HEADER + CHAIN).replace(old, new))


def test_independent_checks_have_no_success_dependency() -> None:
    body = """    first = invoke(resolve) > enter
    second = invoke(other) > enter
    return first, second
"""
    assert not messages(HEADER + body)


@pytest.mark.parametrize(
    "builder",
    FrozenList((
        'return ("git", "log")',
        'base = earlier\n    return ("git", base.stdout)',
        "yield base.stdout",
        "return lambda base: base.stdout",
    )),
)
def test_a_named_builder_must_use_the_input_it_receives(builder: str) -> None:
    assert not messages(
        HEADER.replace('return ("git", "log", base.stdout.strip())', builder)
        + CHAIN
    )
