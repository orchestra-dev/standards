from pathlib import PurePosixPath
from textwrap import dedent
from typing import Final

import pytest
from std.collections import FrozenList, FrozenOrderedDict, OrderedSequence

from standards_python.languages.python import STANDARD_MODULES
from standards_python.rules.banned import FULL_PROJECT, boundary_findings
from standards_python.rules.catalog import IMPORT_THE_NAME

OWN: Final = PurePosixPath("src/housestyle/shell/names.py")
CHECKED: Final = PurePosixPath("src/housestyle/shell/rules.py")


def reached(code: str) -> OrderedSequence[tuple[int, str]]:
    sources = FrozenOrderedDict.of({OWN: "", CHECKED: dedent(code)})
    return FrozenList(
        (finding.line, finding.message)
        for path, finding in boundary_findings(
            sources, standard=STANDARD_MODULES, scope=FULL_PROJECT
        )
        if path == CHECKED and finding.scope == IMPORT_THE_NAME
    )


def told(module: str, name: str) -> str:
    return (
        f"`{module}.{name}` reaches `{name}` through its module;"
        f" fix: `from {module} import {name}`"
    )


@pytest.mark.parametrize(
    ("code", "expected"),
    FrozenList((
        (
            """
            import dataclasses


            @dataclasses.dataclass
            class Token:
                value: str
            """,
            ((5, told("dataclasses", "dataclass")),),
        ),
        (
            "import sys\n\nsys.version_info\n",
            ((3, told("sys", "version_info")),),
        ),
        (
            "import dataclasses as records\n\nrecords.fields\n",
            ((3, told("dataclasses", "fields")),),
        ),
        (
            "import json\n\n\ndef read(load):\n    return json.loads\n",
            ((5, told("json", "loads")),),
        ),
        (
            "import housestyle.shell.names\n\nhousestyle.shell.names.CHECKERS\n",
            ((3, told("housestyle.shell.names", "CHECKERS")),),
        ),
        (
            "import dataclasses\n\ndataclasses.dataclass\ndataclasses.fields\n",
            (
                (3, told("dataclasses", "dataclass")),
                (4, told("dataclasses", "fields")),
            ),
        ),
    )),
)
def test_a_name_reached_through_a_module_is_reported_where_it_is_used(
    code: str,
    expected: OrderedSequence[tuple[int, str]],
) -> None:
    assert reached(code) == expected


@pytest.mark.parametrize(
    "code",
    FrozenList((
        "from astroid import nodes\n\nNode = nodes.NodeNG\n",
        "from housestyle.shell.names import CHECKERS\n",
        "from housestyle.shell import names\n\nnames.CHECKERS\n",
        "import dataclasses\n",
        "class Invoice:\n    total = 1\n\n\nInvoice().total\n",
        "import nonexistent_distribution\n\nnonexistent_distribution.thing\n",
        (
            "import os\nimport sys\n\n\ndef current():\n    return sys.stdout,"
            " sys.stderr, sys.stdin, sys.argv, sys.path, os.environ\n"
        ),
    )),
)
def test_a_name_imported_by_itself_or_from_a_dependency_passes(
    code: str,
) -> None:
    assert reached(code) == ()


@pytest.mark.parametrize(
    "code",
    FrozenList((
        "import re\n\nWORD = re.compile('word')\n",
        "import os\n\n\ndef opened(path):\n    return os.open(path, 0)\n",
        "import subprocess\n\n\ndef run():\n    return subprocess.run\n",
        "import tomllib\nfrom json import loads\n\ntomllib.loads\n",
        (
            "import ast\n\n\ndef names(node):\n"
            "    return [alias for alias in node.names], ast.alias\n"
        ),
        "import json\nimport tomllib\n\njson.load, tomllib.load\n",
        "import collections.abc\n\ncollections.abc.Set\n",
    )),
)
def test_a_name_that_would_clash_passes_through_its_module(code: str) -> None:
    assert reached(code) == ()
