from pathlib import PurePosixPath
from typing import Final
lazy from pathlib import Path

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from checks.plan.end_to_end import STARTS_OWN_PROGRAM, EndToEndSuite, started
from standards_testkit.helpers import ok
from standards_testkit.worktrees import tracked_project, write
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from standards_python.languages.boundaries import evaluated
from standards_python.rules.catalog import SHELL_BOUNDARY
from standards_python.rules.suite_boundaries import (
    evaluate,
    process_matches,
)

TEST: Final = PurePosixPath("tests/test_store.py")
SHELL: Final = FrozenOrderedSet(
    PurePosixPath("src/app/db.py"), PurePosixPath("src/app/fs.py")
)
PRODUCT: Final = FrozenOrderedDict.of_pairs(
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

    assert FrozenList.of(
        (path, finding.line) for path, finding in findings
    ) == (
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

    findings = evaluate(sources, shell=SHELL, suites=FrozenOrderedSet(TEST))

    assert FrozenList.of(
        (path, finding.line) for path, finding in findings
    ) == (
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
    assert next(iter(findings)) == existing
    assert started(findings, suites=FrozenList(EndToEndSuite(path=TEST))) == ()


@pytest.mark.parametrize(
    ("test_source", "extra_files", "extra"),
    FrozenList(
        ("from app import db\nfrom app import core\n", (), 0),
        ("lazy from app import db, fs\n", (), 1),
        ("from app import db, fs\n", (), 1),
        ("from app import db\nimport app.db as second\n", (), 0),
        (
            "from helper import execute\n",
            (
                ("tests/helper.py", "import peer\nfrom app import db\n"),
                ("tests/peer.py", "import helper\nfrom app import db, fs\n"),
            ),
            1,
        ),
        (
            "from helper import execute\n",
            (("tests/helper.py", "from app import core\nimport fake\n"),),
            0,
        ),
    ),
)
def test_shell_modules_are_counted_through_test_support(
    test_source: str,
    extra_files: OrderedSequence[tuple[str, str]],
    *,
    extra: int,
) -> None:
    sources = PRODUCT | FrozenOrderedDict(
        (TEST, test_source),
        *((PurePosixPath(path), text) for path, text in extra_files),
    )

    findings = evaluate(sources, shell=SHELL)

    assert len(findings) == extra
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
    FrozenList(
        ("def test_store(clock): pass\n", CONFTEST, 0),
        ("def test_store(store): pass\n", CONFTEST, 1),
        (
            "import pytest\n@pytest.mark.usefixtures('store')\ndef test_store(): pass\n",
            CONFTEST,
            1,
        ),
        (
            "def test_store(): pass\n",
            CONFTEST.replace(
                "@pytest.fixture\ndef store",
                "@pytest.fixture(autouse=True)\ndef store",
            ),
            1,
        ),
    ),
)
def test_only_used_conftest_fixtures_contribute_shell_modules(
    test_source: str,
    conftest: str,
    *,
    extra: int,
) -> None:
    sources = PRODUCT | FrozenOrderedDict.of({
        TEST: test_source,
        PurePosixPath("tests/conftest.py"): conftest,
    })

    findings = evaluate(sources, shell=SHELL)

    assert len(findings) == extra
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

    [(_, finding)] = findings
    assert (
        "conftest.py::backend -> tests/helper.py -> src/app/fs.py"
        in finding.message
    )


@pytest.mark.parametrize(
    "approval", FrozenList("", '[[e2e]]\npath = "tests/test_store.py"\n')
)
def test_shell_evaluation_uses_tracked_imports_and_approved_suites(
    tmp_path: Path,
    *,
    approval: str,
) -> None:
    project = tracked_project(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": approval,
            "pyproject.toml": (
                '[tool.importlinter]\nroot_package = "app"\n'
                '[[tool.importlinter.contracts]]\nname = "Layers"\ntype = "layers"\n'
                'containers = ["app"]\nlayers = ["shell", "core"]\n'
            ),
            "src/app/__init__.py": "",
            "src/app/shell/__init__.py": "",
            "src/app/shell/db.py": "VALUE = 1\n",
            "src/app/shell/fs.py": "VALUE = 2\n",
            "tests/helper.py": "from app.shell import db, fs\n",
            "tests/test_store.py": "import helper\n",
        }),
    )
    write(
        project,
        files=FrozenOrderedDict.of({
            "tests/test_untracked.py": "import helper\n"
        }),
    )

    findings = ok(evaluated(project)).findings

    if approval:
        assert not findings
    else:
        [finding] = findings
        assert finding.path == TEST
        assert finding.rule == SHELL_BOUNDARY


def test_a_colocated_suite_counts_imported_modules_once_and_omits_itself() -> (
    None
):
    local = PurePosixPath("src/app/device_test.py")
    paths = FrozenOrderedSet(*SHELL, local)
    sources = PRODUCT | FrozenOrderedDict.of({
        local: "from app import db\ndef test_store(): return db.open()\n",
    })
    assert not evaluate(sources, shell=paths)
    both = sources | FrozenOrderedDict.of({
        local: "from app import db, fs\ndef test_store(): return db.open(), fs.open()\n",
    })
    [(file, finding)] = evaluate(both, shell=paths)
    assert file == local
    assert "src/app/fs.py" in finding.message
