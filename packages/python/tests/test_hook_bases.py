from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict
lazy from std.collections import OrderedSequence

from standards_python.rules.banned import RuleScope, run
from standards_python.rules.hook_bases import OWN_HOOK_BASE, from_own_package
from standards_python.rules.pyproject import ProjectRole
from standards_python.rules.source import NO_PATHS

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
    matches = from_own_package(
        FrozenList(match),
        sources=FrozenOrderedDict.of({PATH: text}),
    )
    return (
        next(
            matches,
            None,
        )
        is not None
    )


@pytest.mark.parametrize(
    ("imports", "base"),
    FrozenList(
        ("from app.core import Exporter", "Exporter"),
        ("from app.core import Exporter as Base", "Base"),
        ("from .core import Exporter", "Exporter"),
        ("from app import core", "core.Exporter"),
        ("import app.core", "app.core.Exporter"),
    ),
)
def test_a_hook_base_from_the_file_s_own_package_is_kept(
    imports: str,
    base: str,
) -> None:
    assert kept(imports, base=base)


@pytest.mark.parametrize(
    ("imports", "base"),
    FrozenList(
        ("import ast", "ast.NodeVisitor"),
        ("from yaml import SafeLoader", "SafeLoader"),
        ("from application import Exporter", "Exporter"),
    ),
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
    FrozenList(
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
    ),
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
    candidates = FrozenList(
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
    )
    outcome = run(
        candidates,
        sources=FrozenOrderedDict.of({PATH: source}),
        exceptions=load(None),
        standard=(),
        scope=RuleScope(role=runtime),
    )
    assert (
        FrozenList.of(finding.rule for finding in outcome.findings) == findings
    )


@pytest.mark.parametrize(
    ("imports", "base", "method"),
    FrozenList(
        (
            "lazy from PySide6 import QtWidgets",
            "QtWidgets.QWidget",
            "paintEvent",
        ),
        (
            "from PySide6.QtWidgets import QWidget as Base",
            "Base",
            "mousePressEvent",
        ),
        (
            "import PySide6.QtWidgets as widgets",
            "widgets.QStyledItemDelegate",
            "sizeHint",
        ),
        (
            "from PySide6.QtWidgets import QStyledItemDelegate",
            "QStyledItemDelegate",
            "paint",
        ),
    ),
)
def test_a_stateful_widget_fills_a_documented_hook(
    imports: str,
    base: str,
    method: str,
) -> None:
    assert not any(widget_findings(imports, base=base, method=method))


@pytest.mark.parametrize(
    ("imports", "method", "extra"),
    FrozenList(
        ("from app import QWidget", "paintEvent", ""),
        ("from other_package import QWidget", "paintEvent", ""),
        ("class QWidget: pass", "paintEvent", ""),
        (
            "from PySide6.QtWidgets import QWidget\nQWidget = local",
            "paintEvent",
            "",
        ),
        ("from PySide6.QtWidgets import QWidget", "render", ""),
        ("from PySide6.QtWidgets import QWidget", "paint", ""),
        (
            "from PySide6.QtWidgets import QWidget",
            "paintEvent",
            "    def open(self): pass\n",
        ),
        (
            "from PySide6.QtWidgets import QWidget",
            "paintEvent",
            "    mode = 2\n",
        ),
        (
            "from PySide6.QtWidgets import QWidget",
            "paintEvent",
            "    def paintEvent(self): pass\n",
        ),
    ),
)
def test_a_local_or_unverified_hook_keeps_both_rules(
    imports: str,
    method: str,
    extra: str,
) -> None:
    assert FrozenList.of(
        widget_findings(imports, method=method, extra=extra)
    ) == (
        "structural-inheritance",
        "too-few-public-methods",
    )


def test_a_cached_file_can_shadow_a_framework_package() -> None:
    found = widget_findings(
        "from PySide6.QtWidgets import QWidget",
        unchecked=FrozenList(PurePosixPath("src/PySide6/QtWidgets.py")),
    )
    assert FrozenList.of(found) == (
        "structural-inheritance",
        "too-few-public-methods",
    )


def widget_findings(
    imports: str,
    *,
    base: str = "QWidget",
    method: str = "paintEvent",
    extra: str = "",
    unchecked: OrderedSequence[PurePosixPath] = NO_PATHS,
) -> Iterator[str]:
    source = (
        f"{imports}\n"
        "from typing import final as sealed, override as overrides\n"
        "@sealed\n"
        f"class View({base}):\n"
        "    def __init__(self, model):\n"
        "        super().__init__()\n"
        "        self.model = model\n"
        "    @overrides\n"
        f"    def {method}(self, event):\n"
        "        self.model.draw(event)\n"
        f"{extra}"
    )
    candidates = FrozenList.of(
        Match(
            path=PATH,
            line=imports.count("\n") + 4,
            column=column,
            rule=rule,
            message="",
            item=UNNAMED,
        )
        for column, rule in (
            (10, "structural-inheritance"),
            (0, "too-few-public-methods"),
        )
    )
    outcome = run(
        candidates,
        sources=FrozenOrderedDict.of({PATH: source}),
        exceptions=load(None),
        standard=(),
        scope=RuleScope(unchecked=FrozenList.of(unchecked)),
    )
    return (
        item.rule
        for item in outcome.findings
        if item.rule in {"structural-inheritance", "too-few-public-methods"}
    )
