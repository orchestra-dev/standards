from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.catalog import supported_kind
from standards_testkit.helpers import ok
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Finding
lazy from std.collections import OrderedSequence

from standards_python.languages.python import symbol_rules_judged
from standards_python.rules.catalog import (
    POSITIONAL_SINGLE_ARGUMENT,
    PYTHON_RULES,
)

DEFINITION: Final = (
    "def normalize(text: str) -> str:\n    return text.strip()\n"
)


def reported(
    root: Path,
    *,
    definitions: str,
    consumer: str,
) -> OrderedSequence[Finding]:
    write(
        root,
        files=FrozenOrderedDict.of({
            "pyproject.toml": "",
            "words.py": definitions,
            "use.py": consumer,
        }),
    )
    outcome = ok(
        symbol_rules_judged(
            context(root),
            files=(PurePosixPath("words.py"), PurePosixPath("use.py")),
        )
    )
    return FrozenList(
        finding
        for finding in outcome.findings
        if finding.rule == POSITIONAL_SINGLE_ARGUMENT
    )


@pytest.mark.parametrize(
    ("definitions", "consumer"),
    FrozenList((
        (
            DEFINITION,
            "from words import normalize as trim\nresult = trim(text=value)\n",
        ),
        (DEFINITION, "import words\nresult = words.normalize(text=value)\n"),
        ("", DEFINITION + "result = normalize(text=value)\n"),
        (
            "async def normalize(text=''):\n    return text\n",
            "from words import normalize\nresult = normalize(text=value)\n",
        ),
        (
            "class Word:\n    def __init__(self, text): self.text = text\n",
            "from words import Word\nresult = Word(text=value)\n",
        ),
        (
            "class Word:\n    def __init__(self, text): self.text = text\n    def read(self): return self.text\n",
            "from words import Word\nresult = Word(text=value)\n",
        ),
        (
            "class Word:\n    text: str\n    def __init__(self, /, text): self.text = text\n",
            "from words import Word\nresult = Word(text=value)\n",
        ),
    )),
)
def test_the_same_single_parameter_prefers_a_positional_argument(
    tmp_path: Path,
    *,
    definitions: str,
    consumer: str,
) -> None:
    (finding,) = reported(tmp_path, definitions=definitions, consumer=consumer)
    assert finding.path == PurePosixPath("use.py")
    assert finding.line == len(consumer.splitlines())
    assert "positionally" in finding.message
    assert "`text`" in finding.message
    assert (
        supported_kind(PYTHON_RULES, rule=finding.rule, defined=()) == "rules"
    )


@pytest.mark.parametrize(
    ("definitions", "consumer"),
    FrozenList((
        (DEFINITION, "result = normalize(value)"),
        (
            "def normalize(*, text): return text",
            "result = normalize(text=value)",
        ),
        ("def normalize(text, /): return text", "result = normalize(value)"),
        (
            "def normalize(text, /): return text",
            "result = normalize(text=value)",
        ),
        (
            "def normalize(text, other=None): return text",
            "result = normalize(text=value)",
        ),
        (
            "def normalize(text, *extras): return text",
            "result = normalize(text=value)",
        ),
        (
            "def normalize(text, **extras): return text",
            "result = normalize(text=value)",
        ),
        (
            "def normalize(text, *, mode=0): return text",
            "result = normalize(text=value)",
        ),
        (DEFINITION, "result = normalize(**options)"),
        (DEFINITION, "result = normalize(*options)"),
        (DEFINITION, "result = normalize(wrong=value)"),
        (DEFINITION, "def local(normalize): return normalize(text=value)"),
        ("@decorated\n" + DEFINITION, "result = normalize(text=value)"),
        (
            "from typing import overload\n@overload\n"
            + DEFINITION
            + DEFINITION,
            "result = normalize(text=value)",
        ),
        (
            "from std.record import record\n@record\nclass normalize:\n    text: str",
            "result = normalize(text=value)",
        ),
        (
            "class normalize(Base):\n    def __init__(self, text): pass",
            "result = normalize(text=value)",
        ),
        (
            "class normalize:\n    def __new__(cls, *, text): pass\n    def __init__(self, text): pass",
            "result = normalize(text=value)",
        ),
        (
            "class normalize:\n    def __init__(self, *, text): pass",
            "result = normalize(text=value)",
        ),
        (
            "class normalize:\n    def __init__(self, text): pass\n    __init__ = other",
            "result = normalize(text=value)",
        ),
        ("", "result = external(text=value)"),
    )),
)
def test_required_or_unproven_spellings_are_left_alone(
    tmp_path: Path,
    *,
    definitions: str,
    consumer: str,
) -> None:
    assert not reported(
        tmp_path,
        definitions=definitions,
        consumer=f"from words import normalize\n{consumer}\n",
    )
