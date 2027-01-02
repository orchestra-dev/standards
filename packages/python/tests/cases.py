from pathlib import Path, PurePosixPath
from typing import Final

from standards_testkit.catalogued import Case, Found, fixture_files
from standards_testkit.helpers import entry
from standards_testkit.recordings import recorded
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping

OVERLAP_KINDS_PATH: Final = "src/tally/overlap_kinds.py"
OVERLAP_PATH: Final = "src/tally/overlap.py"
CORE: Final = "src/tally/core.py"
SHELL: Final = "src/tally/shell.py"
TEST_MODULE: Final = "tests/repos/pkg/mod.py"
RECORDED_MODULE: Final = "tests/data/repos/pkg/mod.py"
HEAD: Final = """\
from std.collections import FrozenList, FrozenOrderedDict


def words(text: str) -> FrozenList[str]:
    return FrozenList.of(word.lower() for word in text.split())


def counts(text: str) -> FrozenOrderedDict[str, int]:
    found = words(text)
    return FrozenOrderedDict.of_pairs(
        (word, found.count(word)) for word in found
    )


def report(text: str) -> str:
    return "".join(f"{word} {count}\\n" for word, count in counts(text).items())
"""
UNORDERED_PARAMETER: Final = """


def longest(found: frozenset[str]) -> str:
    return max(found, key=len)
"""
ORDERED_PARAMETER: Final = """


def longest(found: FrozenList[str]) -> str:
    return max(found, key=len)
"""
EFFECT_IMPORT: Final = """\
import os

"""
WRAPPER: Final = """


def tallied(text: str) -> FrozenOrderedDict[str, int]:
    return counts(text)
"""
RANGE_LEN: Final = """


def numbered(text: str, consume) -> None:
    found = words(text)
    for index in range(len(found)):
        consume(index)
"""
ENUMERATED: Final = """


def numbered(text: str) -> FrozenList[str]:
    return FrozenList(
        f"{index} {word}" for index, word in enumerate(words(text))
    )
"""
DIRECT_READ: Final = """\
from pathlib import Path


def read(path: Path) -> bytes:
    return path.read_bytes()
"""
ASYNC_READ: Final = """\
from pathlib import Path


async def read(path: Path) -> bytes:
    return path.read_bytes()
"""
CLOCK: Final = """
from datetime import datetime


def stamped() -> str:
    return datetime.now().isoformat()
"""
PAYLOAD: Final = """
from typing import TypedDict


class Payload(TypedDict, closed=True):
    word: str
"""
UNCALLED: Final = """


def longest(text: str) -> str:
    return max(words(text), key=len)
"""
UNCALLED_PRIVATE: Final = """


def _shortest(text: str) -> str:
    return min(words(text), key=len)
"""
CALLED: Final = """\
import sys

from tally.core import longest, report


def main() -> None:
    text = sys.stdin.read()
    _ = sys.stdout.write(report(text) + longest(text))
"""
UNUSED_IMPORT: Final = """\
import sys

"""
COMMENTED: Final = """\
# counts words

"""
DELIMITED_READ: Final = """\
from pathlib import Path

"""
SPLIT_READ: Final = """


def fields(path: Path) -> FrozenList[str]:
    return FrozenList.of(path.read_text().split(","))
"""
LINES_READ: Final = """


def fields(path: Path) -> FrozenList[str]:
    return FrozenList.of(path.read_text().splitlines())
"""
SCRIPT: Final = "run.py"
SHEBANG: Final = """\
#!/usr/bin/env python3
"""
SHELL_FILE: Final = "build.sh"
ECHO: Final = """\
echo built
"""
YAML_FILE: Final = "config.yml"
SETTING: Final = """\
name: tally
"""
PARTS: Final = "checks.toml"
RESEARCH: Final = "docs/research/engines.md"
FINDINGS: Final = """\
# Engines

Findings that belong in a research issue.
"""
TESTS: Final = ("tests/conftest.py", "tests/test_core.py")
SOURCES_PART: Final = """\
[[part]]
language = "python"
path = "src"
"""
PROJECT_PART: Final = """\
[[part]]
language = "python"
path = "."
"""
WORKFLOW: Final = ".github/workflows/ci.yml"
TWO_COMMANDS: Final = """\
on: push
permissions: {}
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo a; echo b
"""
ONE_COMMAND: Final = """\
on: push
permissions: {}
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: uv run --locked python -m pytest
"""
PYPROJECT: Final = "pyproject.toml"
TALLY: Final = """\
[project]
name = "tally"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = ["std"]

[build-system]
requires = ["uv_build>=0.13,<0.14"]
build-backend = "uv_build"

[dependency-groups]
dev = [
    "ruff", "basedpyright", "vulture", "import-linter",
    "pytest", "hypothesis",
    "mutmut; sys_platform != 'win32'",
]

[tool.uv]
required-version = ">=0.13"

[tool.importlinter]
root_package = "tally"

[[tool.importlinter.contracts]]
name = "core is the bottom layer"
type = "layers"
containers = ["tally"]
layers = ["(__main__)", "shell", "core"]
exhaustive = true

[[tool.importlinter.contracts]]
name = "interfaces reach infrastructure only through the application"
type = "forbidden"
source_modules = ["tally.shell.interfaces"]
forbidden_modules = ["tally.shell.infrastructure"]
allow_indirect_imports = true

[[tool.importlinter.contracts]]
name = "nothing below the interfaces imports them"
type = "forbidden"
source_modules = ["tally.shell.application", "tally.shell.infrastructure"]
forbidden_modules = ["tally.shell.interfaces"]
allow_indirect_imports = true

[[tool.importlinter.contracts]]
name = "infrastructure never calls the application"
type = "forbidden"
source_modules = ["tally.shell.infrastructure"]
forbidden_modules = ["tally.shell.application"]
allow_indirect_imports = true

[[tool.importlinter.contracts]]
name = "the application reaches shared infrastructure only through stores"
type = "forbidden"
source_modules = ["tally.shell.application"]
forbidden_modules = ["tally.shell.infrastructure.shared"]
allow_indirect_imports = true

[[tool.importlinter.contracts]]
name = "shared infrastructure has no domain vocabulary"
type = "forbidden"
source_modules = ["tally.shell.infrastructure.shared"]
forbidden_modules = ["tally.core"]

[[tool.importlinter.contracts]]
name = "stores stand alone"
type = "independence"
modules = ["tally.shell.infrastructure.*"]
ignore_imports = [
    "tally.shell.infrastructure.** -> tally.shell.infrastructure.shared",
    "tally.shell.infrastructure.** -> tally.shell.infrastructure.shared.**",
]
unmatched_ignore_imports_alerting = "none"

[tool.pytest]
strict = true
testpaths = ["tests"]
addopts = ["--hypothesis-profile=fast", "-m", "not slow"]
markers = ["slow: runs only in the full profile"]

[tool.mutmut]
source_paths = ["src/"]
pytest_add_cli_args = ["--hypothesis-profile=mutation"]
"""
TALLY_SHELL: Final = """\
import sys

from tally.core import report


def main() -> None:
    _ = sys.stdout.write(report(sys.stdin.read()))
"""
VENDOR_CALL: Final = """\
import sys

import yaml

from tally.core import report


def main() -> None:
    _ = sys.stdout.write(report(yaml.safe_load(sys.stdin)))
"""
VENDOR_GUARDED: Final = """\
import sys
from typing import Final

import yaml
from pydantic import ConfigDict, Field, with_config

from tally.core import report

CLOSED: Final = ConfigDict(extra="forbid")


@with_config(CLOSED)
class Wire:
    name: str = Field(alias="Name")


def main() -> None:
    try:
        text = yaml.safe_load(sys.stdin)
    except yaml.YAMLError as error:
        raise SystemExit(str(error)) from error
    _ = sys.stdout.write(report(text))
"""
CONFTEST: Final = """\
from hypothesis import settings

settings.register_profile("fast", max_examples=50)
settings.register_profile("full", max_examples=1000)
settings.register_profile(
    "mutation", max_examples=10, deadline=None, derandomize=True
)
"""
PROFILE: Final = "--hypothesis-profile=fast"
TEST_CORE: Final = "tests/test_core.py"
HOOKED_TEST: Final = """\
import pytest

from tally.core import counts


@pytest.fixture(autouse=True)
def sample() -> None:
    _ = counts("a b a")


def test_counts_each_word() -> None:
    assert counts("a b a")["a"] == 2
"""
HELPED_TEST: Final = """\
from functools import cache

from std.collections import FrozenOrderedDict

from tally.core import counts


@cache
def sample() -> FrozenOrderedDict[str, int]:
    return counts("a b a")


def test_counts_each_word() -> None:
    assert sample()["a"] == 2
"""
ADDOPTS: Final = f"drift:tool.pytest.addopts:{PROFILE}"
CAST_IMPORT: Final = """\
from typing import cast

"""
CAST: Final = """

def held(value: object) -> tuple[object, ...]:
    return cast("tuple[object, ...]", value)
"""
ESCAPE_IMPORT: Final = """\
from typing import no_type_check

"""
ESCAPE: Final = """

@no_type_check
def shout(text: str) -> str:
    return text.upper()
"""
TYPE_CHECKING_BLOCK: Final = """\
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from decimal import Decimal


def scaled(amount: Decimal) -> Decimal:
    return amount
"""
LAZY_IMPORT: Final = """\
lazy from decimal import Decimal


def scaled(amount: Decimal) -> Decimal:
    return amount * 2
"""


def stepped(steps: int) -> str:
    body = "    total += 1\n" * (steps - 1)
    return f"\n\ndef counted(text: str) -> None:\n    total = len(text)\n{body}"


CLI: Final = TALLY + '\n[project.scripts]\ntally = "tally.__main__:main"\n'
OVERLAP_KINDS: Final = """\
from dataclasses import dataclass
from typing import Protocol

class Parent:
    pass

@dataclass
class Malformed(Parent):
    def __int__(self) -> int:
        return 0

class Unrelated(Protocol):
    def label(self) -> str: ...

KindAlias = Malformed
type CleanReturn = int | Malformed
"""
OVERLAP_FAILS: Final = """\
from std.effect import effect as use_effect
from std.result import failing as use_result
from typing import Any as Untyped, Optional as Maybe, SupportsInt as IntLike
from tally.overlap_kinds import Malformed as Kind, Parent as Value

@use_result(Kind)
def broad() -> object:
    return Kind()

@use_result(Kind)
def nominal() -> "Maybe[Value | Kind]":
    return Kind()

@use_effect(failing=Kind)
async def structural() -> "IntLike | Kind":
    return Kind()

@use_result(Kind)
def untyped() -> Untyped | Kind:
    return Kind()
"""
OVERLAP_PASSES: Final = """\
from std.effect import effect as use_effect
from std.result import failing as use_result
from tally.overlap_kinds import CleanReturn, KindAlias, Malformed, Unrelated

@use_result(Malformed)
def distinct() -> int | Malformed:
    return 0

@use_result(Malformed)
def concrete() -> list[str] | Malformed:
    return ["value"]

@use_result(Malformed)
def alias() -> CleanReturn:
    return 0

@use_result(Malformed)
def same_kind() -> KindAlias:
    return Malformed()

@use_effect(failing=Malformed)
async def unrelated() -> Unrelated | Malformed:
    return Malformed()
"""


EXAMPLE: Final = FrozenOrderedDict.of({
    PYPROJECT: TALLY,
    "src/tally/__init__.py": "",
    "src/tally/__main__.py": (
        'from tally.shell import main\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'
    ),
    CORE: HEAD,
    SHELL: TALLY_SHELL,
    "tests/conftest.py": CONFTEST,
    "tests/test_core.py": "",
})


def interfaces(*modules: str) -> str:
    listed = ", ".join(f'"{module}"' for module in modules)
    return f"{TALLY}\n[tool.standards]\ninterfaces = [{listed}]\n"


def without_profile() -> str:
    return TALLY.replace(f'"{PROFILE}", ', "")


RECORDED: Final = Path(__file__).parent / "recorded"
SCANS: Final = FrozenList("ast-grep-0.jsonl", "ast-grep-1.jsonl")


def case(
    rule: str,
    check: str,
    files: OrderedMapping[str, str],
    *findings: Found,
    record: str = "",
) -> Case:
    return Case(
        rule=rule,
        check=check,
        files=FrozenOrderedDict.of_pairs(fixture_files(files)),
        findings=FrozenList.of(findings),
        recorded=recorded(RECORDED, name=record),
        record=record,
    )


BASELINE: Final = entry("thresholds.toml", rule="baseline")
CASES: Final = FrozenList(
    case(
        "baseline",
        "exceptions",
        FrozenOrderedDict.of({
            "thresholds.toml": "maximum = 7\n",
            "exceptions.toml": BASELINE,
        }),
        Found(rule="baseline", path=PurePosixPath("exceptions.toml")),
    ),
    case(
        "baseline",
        "exceptions",
        FrozenOrderedDict.of({
            "thresholds.toml": "maximum = 7\n",
            "exceptions.toml": BASELINE
            + 'allowance = {key = ["maximum"], before = 6, after = 7}\n',
        }),
    ),
    case(
        "failure-overlap",
        "failure-overlap",
        FrozenOrderedDict.of({
            OVERLAP_PATH: OVERLAP_FAILS,
            OVERLAP_KINDS_PATH: OVERLAP_KINDS,
        }),
        Found(rule="failure-overlap", path=PurePosixPath(OVERLAP_PATH), line=7),
        Found(
            rule="failure-overlap", path=PurePosixPath(OVERLAP_PATH), line=11
        ),
        Found(
            rule="failure-overlap", path=PurePosixPath(OVERLAP_PATH), line=15
        ),
        Found(
            rule="failure-overlap", path=PurePosixPath(OVERLAP_PATH), line=19
        ),
    ),
    case(
        "failure-overlap",
        "failure-overlap",
        FrozenOrderedDict.of({
            OVERLAP_PATH: OVERLAP_PASSES,
            OVERLAP_KINDS_PATH: OVERLAP_KINDS,
        }),
    ),
    case(
        "IMM005",
        "immutability",
        FrozenOrderedDict.of({CORE: HEAD + UNORDERED_PARAMETER}),
        Found(rule="IMM005", path=PurePosixPath(CORE), line=20),
    ),
    case(
        "IMM005",
        "immutability",
        FrozenOrderedDict.of({CORE: HEAD + ORDERED_PARAMETER}),
    ),
    case(
        "IMM005",
        "immutability",
        FrozenOrderedDict.of({TEST_MODULE: HEAD + UNORDERED_PARAMETER}),
        Found(rule="IMM005", path=PurePosixPath(TEST_MODULE), line=20),
        record="unordered-test-module",
    ),
    case(
        "IMM005",
        "immutability",
        FrozenOrderedDict.of({RECORDED_MODULE: HEAD + UNORDERED_PARAMETER}),
        record="unordered-recorded-module",
    ),
    case(
        "PUR001:os",
        "purity",
        FrozenOrderedDict.of({CORE: EFFECT_IMPORT + HEAD}),
        Found(rule="PUR001:os", path=PurePosixPath(CORE), line=1),
    ),
    case("PUR001:os", "purity", FrozenOrderedDict()),
    case(
        "PUR001:pydantic",
        "purity",
        FrozenOrderedDict.of({CORE: "import pydantic\n\n" + HEAD}),
        Found(rule="PUR001:pydantic", path=PurePosixPath(CORE), line=1),
    ),
    case(
        "PUR001:std.codec",
        "purity",
        FrozenOrderedDict.of({
            CORE: "from std.codec import as_type\n" + HEAD,
        }),
        Found(rule="PUR001:std.codec", path=PurePosixPath(CORE), line=1),
    ),
    case(
        "STR001:tallied",
        "structure",
        FrozenOrderedDict.of({CORE: HEAD + WRAPPER}),
        Found(rule="STR001:tallied", path=PurePosixPath(CORE), line=20),
    ),
    case(
        "STR001:tallied",
        "structure",
        FrozenOrderedDict.of({CORE: HEAD + UNCALLED}),
    ),
    case(
        "for-range-len",
        "rules",
        FrozenOrderedDict.of({CORE: HEAD + RANGE_LEN}),
        Found(rule="for-range-len", path=PurePosixPath(CORE), line=22),
        record="range-len",
    ),
    case(
        "for-range-len",
        "rules",
        FrozenOrderedDict.of({CORE: HEAD + ENUMERATED}),
        record="enumerated",
    ),
    case(
        "setup-from-helpers",
        "rules",
        FrozenOrderedDict.of({TEST_CORE: HOOKED_TEST}),
        Found(rule="setup-from-helpers", path=PurePosixPath(TEST_CORE), line=6),
        record="setup-hook",
    ),
    case(
        "setup-from-helpers",
        "rules",
        FrozenOrderedDict.of({TEST_CORE: HELPED_TEST}),
        record="setup-helper",
    ),
    case(
        "hypothesis-profile-owned",
        "rules",
        FrozenOrderedDict.of({
            TEST_CORE: (
                "from hypothesis import settings as options\n"
                "@options(max_examples=3)\n"
                "@options(derandomize=False)\n"
                "@options(database=None)\n"
                "@options(**{'deadline': None})\n"
                "@options(options(deadline=None))\n"
                "def test_property(): pass\n"
            ),
        }),
        *(
            Found(
                rule="hypothesis-profile-owned",
                path=PurePosixPath(TEST_CORE),
                line=line,
            )
            for line in (2, 3, 4, 5, 6)
        ),
    ),
    case(
        "hypothesis-profile-owned",
        "rules",
        FrozenOrderedDict.of({
            TEST_CORE: (
                "import hypothesis as h\n"
                "@h.settings(print_blob=True)\n"
                "@h.given(h.strategies.integers())\n"
                "def test_property(value): assert isinstance(value, int)\n"
                "def extra_settings(): return {'print_blob': True}\n"
                "@h.settings(**extra_settings())\n"
                "@h.given(h.strategies.booleans())\n"
                "def test_dynamic_settings(value): assert isinstance(value, bool)\n"
                "def with_local_decorator(h):\n"
                "    @h.settings(deadline=None)\n"
                "    def test_shadowed_settings(): pass\n"
            ),
        }),
    ),
    case(
        "hypothesis-explicit-seed",
        "rules",
        FrozenOrderedDict.of({
            TEST_CORE: "import hypothesis as h\n@h.seed(4)\nasync def test_property(): pass\n",
        }),
        Found(
            rule="hypothesis-explicit-seed",
            path=PurePosixPath(TEST_CORE),
            line=2,
        ),
    ),
    case(
        "hypothesis-explicit-seed",
        "rules",
        FrozenOrderedDict.of({
            TEST_CORE: (
                "from hypothesis import example, given, seed, strategies\n"
                "@given(strategies.integers())\n"
                "@example(4)\n"
                "def test_property(value): assert isinstance(value, int)\n"
                "def with_local_decorator(seed):\n"
                "    @seed(4)\n"
                "    def test_shadowed_seed(): pass\n"
            ),
        }),
    ),
    case(
        "deterministic-test-input",
        "rules",
        FrozenOrderedDict.of({
            TEST_CORE: (
                "import random\n"
                "from datetime import datetime as timestamp\n"
                "from secrets import token_hex as token\n"
                "from time import time as wall_time, time_ns\n"
                "from uuid import uuid4 as new_id, uuid6, uuid7\n"
                "def test_input():\n"
                "    random.random()\n"
                "    from random import Random\n"
                "    Random()\n"
                "    wall_time()\n"
                "    time_ns()\n"
                "    timestamp.now()\n"
                "    token()\n"
                "    new_id()\n"
                "    uuid6()\n"
                "    uuid7()\n"
            ),
        }),
        *(
            Found(
                rule="deterministic-test-input",
                path=PurePosixPath(TEST_CORE),
                line=line,
            )
            for line in (7, 9, 10, 11, 12, 13, 14, 15, 16)
        ),
    ),
    case(
        "deterministic-test-input",
        "rules",
        FrozenOrderedDict.of({
            TEST_CORE: (
                "from datetime import date, datetime\n"
                "from uuid import UUID, uuid4\n"
                "import time\n"
                "from random import Random, random\n"
                "class ManualClock:\n"
                "    def time(self): return 7.0\n"
                "def test_input(time=ManualClock(), random=lambda: 4):\n"
                "    uuid4 = lambda: UUID(int=1)\n"
                "    assert uuid4() == UUID(int=1)\n"
                "    assert time.time() == 7.0\n"
                "    assert random() == 4\n"
                "    assert Random(4).random() == Random(4).random()\n"
                "def test_fixed_date():\n"
                "    assert datetime(2026, 12, 15).date() == date(2026, 12, 15)\n"
            ),
            CORE: "import time\n\ndef observed():\n    return time.time()\n",
        }),
    ),
    case(
        "direct-io",
        "rules",
        FrozenOrderedDict.of({SHELL: DIRECT_READ}),
        Found(rule="direct-io", path=PurePosixPath(SHELL), line=5),
    ),
    case(
        "direct-io",
        "rules",
        FrozenOrderedDict.of({SHELL: ASYNC_READ}),
    ),
    case(
        "clock-read",
        "rules",
        FrozenOrderedDict.of({CORE: CLOCK}),
        Found(rule="clock-read", path=PurePosixPath(CORE), line=6),
        record="clock-read",
    ),
    case(
        "clock-read",
        "rules",
        FrozenOrderedDict.of({SHELL: CLOCK}),
        record="clock-read-shell",
    ),
    case(
        "typeddict-in-shell",
        "rules",
        FrozenOrderedDict.of({CORE: PAYLOAD}),
        Found(rule="typeddict-in-shell", path=PurePosixPath(CORE), line=5),
        record="typeddict-in-core",
    ),
    case(
        "typeddict-in-shell",
        "rules",
        FrozenOrderedDict.of({SHELL: PAYLOAD}),
        record="typeddict-in-shell",
    ),
    case(
        "guarded-vendor-calls",
        "guarded-vendor-calls",
        FrozenOrderedDict.of({SHELL: VENDOR_CALL}),
        Found(rule="guarded-vendor-calls", path=PurePosixPath(SHELL), line=9),
    ),
    case(
        "guarded-vendor-calls",
        "guarded-vendor-calls",
        FrozenOrderedDict.of({SHELL: VENDOR_GUARDED}),
    ),
    case(
        "cli-main",
        "cli-main",
        FrozenOrderedDict.of({PYPROJECT: CLI}),
    ),
    case(
        "cli-main",
        "cli-main",
        FrozenOrderedDict.of({
            PYPROJECT: CLI.replace("tally.__main__:main", "tally.shell:main"),
        }),
        Found(rule="cli-main", path=PurePosixPath(PYPROJECT), line=1),
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({CORE: HEAD + UNCALLED}),
        Found(rule="unused", path=PurePosixPath(CORE), line=20),
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({CORE: HEAD + UNCALLED, SHELL: CALLED}),
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({
            PYPROJECT: interfaces("tally.core"),
            CORE: HEAD + UNCALLED,
        }),
        record="declared-interface",
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({
            PYPROJECT: interfaces("tally.core"),
            CORE: HEAD + UNCALLED + UNCALLED_PRIVATE,
        }),
        Found(rule="unused", path=PurePosixPath(CORE), line=25),
        record="private-in-interface",
    ),
    case(
        "unused",
        "unused",
        FrozenOrderedDict.of({
            PYPROJECT: interfaces("tally.shell"),
            CORE: HEAD + UNCALLED,
        }),
        Found(rule="unused", path=PurePosixPath(CORE), line=20),
        record="undeclared-interface",
    ),
    case(
        "F401",
        "lint",
        FrozenOrderedDict.of({CORE: UNUSED_IMPORT + HEAD}),
        Found(rule="F401", path=PurePosixPath(CORE), line=1),
        record="unused-import",
    ),
    case("F401", "lint", FrozenOrderedDict(), record="no-unused-import"),
    case(
        "F401",
        "lint",
        FrozenOrderedDict.of({TEST_MODULE: UNUSED_IMPORT + HEAD}),
        Found(rule="F401", path=PurePosixPath(TEST_MODULE), line=1),
        record="unused-import-test-module",
    ),
    case(
        "F401",
        "lint",
        FrozenOrderedDict.of({RECORDED_MODULE: UNUSED_IMPORT + HEAD}),
        record="unused-import-recorded-module",
    ),
    case(
        "TID251",
        "lint",
        FrozenOrderedDict.of({CORE: CAST_IMPORT + HEAD + CAST}),
        Found(rule="TID251", path=PurePosixPath(CORE), line=1),
        record="cast",
    ),
    case(
        "TID251",
        "lint",
        FrozenOrderedDict.of({CORE: ESCAPE_IMPORT + HEAD + ESCAPE}),
        Found(rule="TID251", path=PurePosixPath(CORE), line=1),
        record="no-type-check",
    ),
    case(
        "TID251",
        "lint",
        FrozenOrderedDict.of({CORE: TYPE_CHECKING_BLOCK}),
        Found(rule="TID251", path=PurePosixPath(CORE), line=1),
        record="type-checking",
    ),
    case(
        "TID251",
        "lint",
        FrozenOrderedDict.of({CORE: LAZY_IMPORT}),
        record="lazy-import",
    ),
    case(
        "PLR0915",
        "lint",
        FrozenOrderedDict.of({CORE: HEAD + stepped(21)}),
        Found(rule="PLR0915", path=PurePosixPath(CORE), line=19),
        record="21-statements",
    ),
    case(
        "PLR0915",
        "lint",
        FrozenOrderedDict.of({CORE: HEAD + stepped(20)}),
        record="20-statements",
    ),
    case(
        "comment",
        "exceptions",
        FrozenOrderedDict.of({CORE: COMMENTED + HEAD}),
        Found(rule="comment", path=PurePosixPath(CORE), line=1),
    ),
    case("comment", "exceptions", FrozenOrderedDict()),
    case(
        "record-format",
        "exceptions",
        FrozenOrderedDict.of({CORE: DELIMITED_READ + HEAD + SPLIT_READ}),
        Found(rule="record-format", path=PurePosixPath(CORE), line=23),
    ),
    case(
        "record-format",
        "exceptions",
        FrozenOrderedDict.of({CORE: DELIMITED_READ + HEAD + LINES_READ}),
    ),
    case(
        "mode",
        "mode",
        FrozenOrderedDict.of({SCRIPT: SHEBANG}),
        Found(rule="mode", path=PurePosixPath(SCRIPT)),
    ),
    case("mode", "mode", FrozenOrderedDict()),
    case(
        "shell-script",
        "mode",
        FrozenOrderedDict.of({SHELL_FILE: ECHO}),
        Found(rule="shell-script", path=PurePosixPath(SHELL_FILE)),
    ),
    case("shell-script", "mode", FrozenOrderedDict()),
    case(
        "yaml-config",
        "mode",
        FrozenOrderedDict.of({YAML_FILE: SETTING}),
        Found(rule="yaml-config", path=PurePosixPath(YAML_FILE)),
    ),
    case("yaml-config", "mode", FrozenOrderedDict.of({WORKFLOW: ONE_COMMAND})),
    case(
        "parts",
        "parts",
        FrozenOrderedDict.of({PARTS: SOURCES_PART}),
        *(Found(rule="parts", path=PurePosixPath(path)) for path in TESTS),
    ),
    case("parts", "parts", FrozenOrderedDict.of({PARTS: PROJECT_PART})),
    case(
        "markdown",
        "markdown",
        FrozenOrderedDict.of({RESEARCH: FINDINGS}),
        Found(rule="markdown", path=PurePosixPath(RESEARCH)),
    ),
    case("markdown", "markdown", FrozenOrderedDict.of({"README.md": FINDINGS})),
    case(
        "workflows/run",
        "workflows",
        FrozenOrderedDict.of({WORKFLOW: TWO_COMMANDS}),
        Found(rule="workflows/run", path=PurePosixPath(WORKFLOW)),
        record="two-commands",
    ),
    case(
        "workflows/run",
        "workflows",
        FrozenOrderedDict.of({WORKFLOW: ONE_COMMAND}),
        record="one-command",
    ),
    case(
        ADDOPTS,
        "exceptions",
        FrozenOrderedDict.of({PYPROJECT: without_profile()}),
        Found(rule=ADDOPTS, path=PurePosixPath(PYPROJECT)),
    ),
    case(ADDOPTS, "exceptions", FrozenOrderedDict()),
)
