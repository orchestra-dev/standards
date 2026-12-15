from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.hook_bases import OWN_HOOK_BASE, from_own_package

PATH: Final = "src/app/shell/exporters.py"
HOOK: Final = "@final\nclass CsvExporter({base}):\n    pass\n"


def kept(imports: str, *, base: str, rule: str = OWN_HOOK_BASE) -> bool:
    text = f"{imports}\n{HOOK.format(base=base)}"
    line = text.splitlines().index(f"class CsvExporter({base}):") + 1
    match = Match(
        path=PurePosixPath(PATH),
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
