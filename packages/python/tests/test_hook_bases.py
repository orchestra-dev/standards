from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from standards_python.rules.banned import RuleScope, run
from standards_python.rules.hook_bases import OWN_HOOK_BASE, from_own_package
from standards_python.rules.pyproject import ProjectRole

PATH: Final = PurePosixPath("src/app/shell/exporters.py")
HOOK: Final = "@final\nclass CsvExporter({base}):\n    pass\n"


def kept(imports: str, *, base: str, rule: str = OWN_HOOK_BASE) -> bool:
    text = f"{imports}\n{HOOK.format(base=base)}"
    line = text.splitlines().index(f"class CsvExporter({base}):") + 1
    match = Match(
        path=PATH,
        line=line,
        column=len("class CsvExporter("),
        rule=rule,
        message="",
        item=UNNAMED,
    )
    return (
        next(
            from_own_package(
                FrozenList((match,)),
                sources=FrozenOrderedDict.of({PATH: text}),
            ),
            None,
        )
        is not None
    )


@pytest.mark.parametrize(
    ("imports", "base"),
    FrozenList((
        ("from app.core import Exporter", "Exporter"),
        ("from app.core import Exporter as Base", "Base"),
        ("from .core import Exporter", "Exporter"),
        ("from app import core", "core.Exporter"),
        ("import app.core", "app.core.Exporter"),
    )),
)
def test_a_hook_base_from_the_file_s_own_package_is_kept(
    imports: str,
    base: str,
) -> None:
    assert kept(imports, base=base)


@pytest.mark.parametrize(
    ("imports", "base"),
    FrozenList((
        ("import ast", "ast.NodeVisitor"),
        ("from yaml import SafeLoader", "SafeLoader"),
        ("from application import Exporter", "Exporter"),
    )),
)
def test_a_hook_base_from_another_package_is_dropped(
    imports: str,
    base: str,
) -> None:
    assert not kept(imports, base=base)


def test_another_rule_s_match_is_kept_whatever_its_base() -> None:
    assert kept("import ast", base="ast.NodeVisitor", rule="other")


@pytest.mark.parametrize(
    ("imports", "method", "runtime", "findings"),
    FrozenList((
        (
            "from selectors import DefaultSelector as Base",
            "select",
            "runtime",
            (),
        ),
        (
            "from asyncio import SelectorEventLoop as Base",
            "time",
            "runtime",
            (),
        ),
        (
            "from concurrent.futures import ThreadPoolExecutor as Base",
            "submit",
            "runtime",
            (),
        ),
        (
            "from selectors import DefaultSelector as Base",
            "select",
            None,
            ("structural-inheritance", "too-few-public-methods"),
        ),
        (
            "from app.core import DefaultSelector as Base",
            "select",
            "runtime",
            ("structural-inheritance", "too-few-public-methods"),
        ),
        (
            "from selectors import DefaultSelector as Base",
            "render",
            "runtime",
            ("structural-inheritance", "too-few-public-methods"),
        ),
    )),
)
def test_only_a_runtime_subclass_with_a_resolved_hook_uses_base_methods(
    imports: str,
    method: str,
    *,
    runtime: ProjectRole | None,
    findings: OrderedSequence[str],
) -> None:
    source = (
        f"{imports}\n"
        "from typing import final as sealed, override as overrides\n"
        "@sealed\n"
        "class Driver(Base):\n"
        "    def __init__(self, state):\n"
        "        super().__init__()\n"
        "        self._state = state\n"
        "    @overrides\n"
        f"    def {method}(self):\n"
        "        return self._state.advance()\n"
    )
    candidates = FrozenList((
        Match(
            path=PATH,
            line=4,
            column=12,
            rule="structural-inheritance",
            message="inherits behavior",
            item=UNNAMED,
        ),
        Match(
            path=PATH,
            line=4,
            column=0,
            rule="too-few-public-methods",
            message="too few methods",
            item=UNNAMED,
        ),
    ))
    outcome = run(
        candidates,
        sources=FrozenOrderedDict.of({PATH: source}),
        exceptions=load(None),
        standard=(),
        scope=RuleScope(role=runtime),
    )
    assert FrozenList(finding.rule for finding in outcome.findings) == findings
