from ast import parse
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from std.collections import FrozenList

from standards_python.languages.sourced import indexed
from standards_python.rules.step_composition import findings

HEADER: Final = """from std.stream import step as stage
from std.effect import do as flow, Steps

@stage
def price_items(units: int) -> int:
    return units * 10

@stage
def apply_discounts(price: int) -> float:
    return price * 0.9

@stage
@flow
def total(units: int) -> Steps[float, ValueError]:
"""
BODY: Final = """    price = yield from (units >> price_items)
    return (yield from (price >> apply_discounts))
"""


def messages(source: str) -> Iterator[str]:
    tree = parse(source)
    kinds = indexed(tree, PurePosixPath("shop.py"), root=Path.cwd())
    return (finding.message for finding in findings(tree, kinds=kinds))


def test_resolved_linear_steps_name_the_composed_expression() -> None:
    [line] = messages(HEADER + BODY)
    assert "total = price_items >> apply_discounts" in line
    middle = "    gross = yield from (price >> price_items)\n"
    [longer] = messages(
        HEADER
        + BODY.replace("    return", middle + "    return").replace(
            "price >> apply", "gross >> apply"
        )
    )
    assert "total = price_items >> price_items >> apply_discounts" in longer


@pytest.mark.parametrize(
    "body",
    FrozenList(
        BODY.replace("price >> apply", "units >> apply"),
        BODY + "    return 0\n",
        BODY.replace("price =", "units =").replace("price >>", "units >>"),
        BODY.replace("price >> apply_discounts", "price >> total"),
        BODY.replace("price >> apply_discounts", "price >> make_discount()"),
        BODY.replace("price >> apply_discounts", "price >> 1"),
        BODY.replace(
            "price >> apply_discounts", "(price + units) >> apply_discounts"
        ),
        "    if units < 0: return 0\n" + BODY,
        "    with held():\n        charge()\n" + BODY,
        "    price = yield from (units >> price_items)\n    return price\n",
        "    price = yield from (units >> price_items)\n    return (yield from (price >> consume))\n",
    ),
)
def test_a_step_that_does_other_work_keeps_its_body(body: str) -> None:
    assert not FrozenList.of(messages(HEADER + body))


@pytest.mark.parametrize(
    "header",
    FrozenList(
        HEADER.replace("@stage\n@flow", "@flow"),
        HEADER.replace("std.stream", "elsewhere"),
        HEADER.replace("std.effect", "elsewhere"),
        HEADER.replace("@stage\n@flow", "flow = foreign\n@stage\n@flow"),
        HEADER.replace(
            "def total(units: int)", "def total(units: int, price_items)"
        ),
        HEADER.replace("def total(units: int)", "def total(*, units: int)"),
        HEADER.replace("@stage\ndef price_items", "def price_items"),
        HEADER.replace("@stage\n@flow", "price_items = 4\n@stage\n@flow"),
    ),
)
def test_only_a_std_step_over_do_with_existing_pipelines_is_composed(
    header: str,
) -> None:
    assert not FrozenList.of(messages(header + BODY))


def test_pipeline_construction_timing_and_shadowing_are_preserved() -> None:
    late = HEADER.replace(
        "@stage\ndef price_items(units: int) -> int:\n    return units * 10\n",
        "",
    )
    assert not FrozenList.of(
        messages(
            late + BODY + "\n@stage\ndef price_items(value): return value\n"
        )
    )
    assert not FrozenList.of(messages(HEADER + BODY + "\nprice_items = 2\n"))
    assert not FrozenList.of(
        messages(
            HEADER
            + BODY.replace("price =", "apply_discounts =").replace(
                "price >>", "apply_discounts >>"
            )
        )
    )


def test_an_existing_step_value_can_be_composed() -> None:
    alias = HEADER.replace(
        "@stage\ndef price_items(units: int) -> int:\n    return units * 10",
        "price_items = stage(underlying)",
    )
    [line] = messages(alias + BODY)
    assert "total = price_items >> apply_discounts" in line
