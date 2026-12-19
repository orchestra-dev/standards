from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from checks.plan.end_to_end import STARTS_OWN_PROGRAM, EndToEndSuite, started
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from standards_python.rules.test_boundaries import evaluate, process_matches

TEST: Final = PurePosixPath("tests/test_store.py")
SHELL: Final = FrozenOrderedSet((
    PurePosixPath("src/app/db.py"),
    PurePosixPath("src/app/fs.py"),
))
PRODUCT: Final = FrozenOrderedDict(
    (path, "") for path in (*SHELL, PurePosixPath("src/app/core.py"))
)


def test_process_calls_resolve_import_aliases_and_pytester() -> None:
    sources = FrozenOrderedDict.of({
        TEST: (
            "from subprocess import run as launch\n"
            "from asyncio import create_subprocess_exec as start\n"
            "from shutil import which\n"
            "def test_store(pytester):\n"
            "    launch('db')\n"
            "    start('db')\n"
            "    which('db')\n"
            "    pytester.runpytest_subprocess()\n"
            "def test_fake(launch):\n"
            "    launch('fake')\n"
        ),
        PurePosixPath(
            "tests/data/example.py"
        ): "from os import system\nsystem('db')\n",
    })

    findings = evaluate(sources, shell=SHELL)

    assert FrozenList((path, finding.line) for path, finding in findings) == (
        (TEST, 5),
        (TEST, 6),
        (TEST, 7),
        (TEST, 8),
    )


def test_declared_suite_keeps_its_eight_start_budget() -> None:
    sources = FrozenOrderedDict.of({
        TEST: "import subprocess\n" + "subprocess.run('db')\n" * 9,
        PurePosixPath("tests/helper.py"): "import os\nos.system('db')\n",
    })

    findings = evaluate(sources, shell=SHELL, suites=FrozenOrderedSet((TEST,)))

    assert FrozenList((path, finding.line) for path, finding in findings) == (
        (PurePosixPath("tests/helper.py"), 2),
        (TEST, 10),
    )


def test_existing_and_resolved_starts_share_one_budget() -> None:
    sources = FrozenOrderedDict.of({
        TEST: "import subprocess\n" + "subprocess.run('db')\n" * 8,
    })
    existing = Match(
        path=TEST,
        line=2,
        column=0,
        rule=STARTS_OWN_PROGRAM,
        message="existing diagnostic",
        item=UNNAMED,
    )
    findings = process_matches(sources, existing=(existing,))

    assert len(findings) == 8
    assert findings[0] == existing
    assert (
        started(findings, suites=FrozenList((EndToEndSuite(path=TEST),))) == ()
    )


@pytest.mark.parametrize(
    ("test_source", "extra_files", "extra"),
    FrozenList((
        ("from app import db\nfrom app import core\n", (), False),
        ("lazy from app import db, fs\n", (), True),
        (
            "from helper import execute\n",
            (
                ("tests/helper.py", "import peer\nfrom app import db\n"),
                ("tests/peer.py", "import helper\nfrom app import db, fs\n"),
            ),
            True,
        ),
        (
            "from helper import execute\n",
            (("tests/helper.py", "from app import core\nimport fake\n"),),
            False,
        ),
    )),
)
def test_shell_modules_are_counted_through_test_support(
    test_source: str,
    extra_files: OrderedSequence[tuple[str, str]],
    *,
    extra: bool,
) -> None:
    sources = PRODUCT | FrozenOrderedDict((
        (TEST, test_source),
        *((PurePosixPath(path), text) for path, text in extra_files),
    ))

    findings = evaluate(sources, shell=SHELL)

    assert bool(findings) == extra
    assert all(
        path == TEST and "src/app/fs.py" in found.message
        for path, found in findings
    )


CONFTEST: Final = (
    "import pytest\n"
    "from app import db, fs\n"
    "@pytest.fixture\n"
    "def clock():\n"
    "    return 0\n"
    "@pytest.fixture\n"
    "def store():\n"
    "    return build_store()\n"
    "def build_store():\n"
    "    return db.open(), fs.open()\n"
)


@pytest.mark.parametrize(
    ("test_source", "conftest", "extra"),
    FrozenList((
        ("def test_store(clock): pass\n", CONFTEST, False),
        ("def test_store(store): pass\n", CONFTEST, True),
        (
            "import pytest\n@pytest.mark.usefixtures('store')\ndef test_store(): pass\n",
            CONFTEST,
            True,
        ),
        (
            "def test_store(): pass\n",
            CONFTEST.replace(
                "@pytest.fixture\ndef store",
                "@pytest.fixture(autouse=True)\ndef store",
            ),
            True,
        ),
    )),
)
def test_only_used_conftest_fixtures_contribute_shell_modules(
    test_source: str, conftest: str, *, extra: bool
) -> None:
    sources = PRODUCT | FrozenOrderedDict.of({
        TEST: test_source,
        PurePosixPath("tests/conftest.py"): conftest,
    })

    findings = evaluate(sources, shell=SHELL)

    assert bool(findings) == extra
    assert all(
        "tests/conftest.py::store" in found.message for _, found in findings
    )


def test_nearest_conftest_shadows_an_outer_fixture() -> None:
    sources = PRODUCT | FrozenOrderedDict.of({
        PurePosixPath(
            "tests/nested/test_store.py"
        ): "def test_store(store): pass\n",
        PurePosixPath("tests/conftest.py"): CONFTEST,
        PurePosixPath("tests/nested/conftest.py"): (
            "import pytest\n@pytest.fixture\ndef store(): return 0\n"
        ),
    })

    assert evaluate(sources, shell=SHELL) == ()


def test_an_unused_binding_from_a_shared_import_does_not_count() -> None:
    sources = PRODUCT | FrozenOrderedDict.of({
        TEST: "def test_store(store): pass\n",
        PurePosixPath("tests/conftest.py"): (
            "import pytest\n"
            "from app import db, fs\n"
            "@pytest.fixture\n"
            "def store(): return db.open()\n"
            "@pytest.fixture\n"
            "def storage(): return fs.open()\n"
        ),
    })

    assert evaluate(sources, shell=SHELL) == ()


def test_a_fixture_reaches_shell_modules_through_another_fixture_and_helper() -> (
    None
):
    sources = PRODUCT | FrozenOrderedDict.of({
        TEST: "def test_store(store): pass\n",
        PurePosixPath("tests/conftest.py"): (
            "import pytest\n"
            "from helper import build\n"
            "@pytest.fixture\n"
            "def store(backend): return backend\n"
            "@pytest.fixture\n"
            "def backend(): return build()\n"
        ),
        PurePosixPath("tests/helper.py"): "from app import db, fs\n",
    })

    findings = evaluate(sources, shell=SHELL)

    assert len(findings) == 1
    assert (
        "conftest.py::backend -> tests/helper.py -> src/app/fs.py"
        in findings[0][1].message
    )
