from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterable

import pytest
from checks.base.imports import ModuleSource, PackageSource, Source, source
from checks.base.schema import EMPTY_MAPPING
from standards_testkit.fixes import assert_lines_name_the_fix
from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    OrderedMapping,
    OrderedSequence,
)
lazy from checks.base.values import Outcome

from tests.texts import (
    core_modules,
    core_paths,
    effect_paths,
    purity_run,
    shell_paths,
    trusted_modules,
)

ONLY_DATA: Final = (
    "fix: take the plain values it would give, and keep it in the shell, or,"
    " if it can't apply, a `PUR003` exception with its reason"
)

ASYNC: Final = (
    "fix: return a `std.effect` description for the shell to run, or make it"
    " a plain `def` and await in the shell"
)


def imports(module: str) -> str:
    return (
        f"the core imports `{module}`; fix: import it in the shell and pass"
        f" its results into the core, or, if `{module}` is pure, a"
        f" `PUR001:{module}` exception with its reason"
    )


PYPROJECT: Final = """
[[tool.importlinter.contracts]]
type = "layers"
containers = ["app"]
layers = ["(__main__)", "shell", "core"]
"""


def checked(
    paths: Iterable[PurePosixPath],
    texts: OrderedMapping[str, str],
) -> Outcome:
    exceptions = load(texts.get("exceptions.toml"))
    return purity_run(
        texts.get("pyproject.toml"),
        FrozenOrderedDict.of_pairs(
            (path, texts.get(path.as_posix(), "")) for path in paths
        ),
        exceptions,
    )


CORE_SOURCE: Final = PurePosixPath("src/app/core/m.py")


def findings(
    code: str,
    path: PurePosixPath = CORE_SOURCE,
    exceptions: str | None = None,
) -> OrderedSequence[str]:
    texts = FrozenOrderedDict.of({
        "pyproject.toml": PYPROJECT,
        path.as_posix(): code,
        **(
            FrozenOrderedDict.of({"exceptions.toml": exceptions})
            if exceptions is not None
            else EMPTY_MAPPING
        ),
    })
    outcome = checked((path,), texts)
    assert_lines_name_the_fix(
        FrozenList.of(
            line for line in outcome.lines[:-1] if line.startswith(f"{path}:")
        ),
    )
    return FrozenList.of(
        line.removeprefix(f"{path}:") for line in outcome.lines[:-1]
    )


@pytest.mark.parametrize(
    ("pyproject", "expected"),
    FrozenList(
        (PYPROJECT, ("app.core",)),
        (
            '[[tool.importlinter.contracts]]\ntype = "layers"\ncontainers = ["a", "b"]\nlayers = ["x", "(c | d : e)"]\n',
            ("a.c", "a.d", "a.e", "b.c", "b.d", "b.e"),
        ),
        (
            '[[tool.importlinter.contracts]]\ntype = "layers"\ncontainers = ["a"]\nlayers = []\n',
            (),
        ),
        (
            '[[tool.importlinter.contracts]]\ntype = "forbidden"\ncontainers = ["a"]\nlayers = ["c"]\n',
            (),
        ),
        (None, ()),
    ),
)
def test_core_modules(
    pyproject: str | None,
    expected: OrderedSequence[str],
) -> None:
    assert core_modules(pyproject) == expected


def test_a_dependency_is_trusted_for_its_cores_and_its_pure_list() -> None:
    declared = (
        '[tool.standards]\npure = ["lib.record"]\n'
        '[[tool.importlinter.contracts]]\ntype = "layers"\n'
        'containers = ["lib"]\nlayers = ["core"]\n'
    )
    assert trusted_modules(declared) == ("lib.core", "lib.record")


def test_shell_paths_are_the_layered_modules_outside_the_core() -> None:
    paths = (
        PurePosixPath("src/app/shell.py"),
        PurePosixPath("src/app/core/m.py"),
        PurePosixPath("tests/test_m.py"),
    )
    assert shell_paths(PYPROJECT, paths) == (PurePosixPath("src/app/shell.py"),)


def test_tools_take_effects_as_the_shell_does() -> None:
    paths = (
        PurePosixPath("tools/golden.py"),
        PurePosixPath("src/app/shell.py"),
        PurePosixPath("src/app/core/m.py"),
        PurePosixPath("tools/test_golden.py"),
    )
    assert effect_paths(PYPROJECT, paths) == (
        PurePosixPath("tools/golden.py"),
        PurePosixPath("src/app/shell.py"),
    )


def test_tools_take_effects_in_a_project_without_layers() -> None:
    paths = (PurePosixPath("tools/golden.py"), PurePosixPath("src/app/m.py"))
    assert effect_paths(None, iter(paths)) == (
        PurePosixPath("tools/golden.py"),
    )


def test_conftest_files_are_neither_core_nor_shell() -> None:
    paths = (
        PurePosixPath("src/app/conftest.py"),
        PurePosixPath("src/app/core/conftest.py"),
    )
    assert shell_paths(PYPROJECT, paths) == ()
    assert (
        findings("import os\n", PurePosixPath("src/app/core/conftest.py")) == ()
    )


def test_a_test_support_part_is_neither_core_nor_shell() -> None:
    support = f'[project]\nname = "standards-testkit"\n{PYPROJECT}'
    paths = (
        PurePosixPath("src/app/shell.py"),
        PurePosixPath("src/app/core/m.py"),
    )
    assert shell_paths(support, paths) == ()
    assert core_paths(support, paths) == ()


@pytest.mark.parametrize(
    ("path", "module", "variant"),
    FrozenList(
        (PurePosixPath("src/app/core/m.py"), "app.core.m", ModuleSource),
        (PurePosixPath("app/core/__init__.py"), "app.core", PackageSource),
        (PurePosixPath("src/app.py"), "app", ModuleSource),
        (PurePosixPath("src/__init__.py"), "", PackageSource),
        (PurePosixPath("lib/src/app.py"), "lib.src.app", ModuleSource),
    ),
)
def test_source(
    path: PurePosixPath,
    module: str,
    *,
    variant: type[Source],
) -> None:
    found = source(path)
    assert str(found.module) == module
    assert isinstance(found, variant)


def test_only_core_files_are_checked() -> None:
    assert findings("import os\n", PurePosixPath("src/app/shell.py")) == ()
    assert findings("import os\n", PurePosixPath("src/app/corex.py")) == ()
    assert findings("import os\n", PurePosixPath("src/app/core.py")) == (
        f"1:1: PUR001 {imports('os')}",
    )


@pytest.mark.parametrize(
    "code",
    FrozenList(
        "import json\nimport collections.abc\nfrom typing import cast\n",
        "import ast\nimport tomllib\nfrom urllib.parse import quote\n",
        "from pathlib import PurePosixPath, PureWindowsPath, PurePath\n",
        "lazy from pathlib import Path\nclass Target:\n    path: Path\n",
        "lazy from pathlib import Path as DiskPath\ndef f(path: DiskPath | None) -> tuple[DiskPath, ...]: ...\n",
        "from tokenize import COMMENT, TokenError, generate_tokens\n",
        "from app.core import other\nfrom . import sibling\nfrom .x import y\n",
        "import app.core.other\n",
        "from markdown_it import MarkdownIt\nimport tomli_w\n",
        "from std.result import Ok\nfrom std import result\n",
        "from std.effect import Effect, do\nfrom std import effect\n",
        "from std.consumers import tallied\n",
        "import tree_sitter\nimport tree_sitter_rust, tree_sitter_typescript\n",
        "import tree_sitter_python\nfrom pydantic_core import from_json\n",
        "from xml.parsers import expat\nimport xml.parsers.expat\n",
        "from app import core\n",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import os\n",
        "import typing\nif typing.TYPE_CHECKING:\n    from os import path\n",
    ),
)
def test_pure_imports(code: str) -> None:
    assert findings(code) == ()


@pytest.mark.parametrize(
    ("code", "module"),
    FrozenList(
        ("import os\n", "os"),
        ("import urllib.request\n", "urllib.request"),
        ("from pathlib import Path\n", "pathlib"),
        ("from pathlib import Path\nroot: Path\n", "pathlib"),
        ("lazy from pathlib import Path\nroot = Path.cwd()\n", "pathlib"),
        (
            "lazy from pathlib import Path as DiskPath\nroot: DiskPath = DiskPath('.')\n",
            "pathlib",
        ),
        (
            "lazy from pathlib import Path\ndef f(path: Path = Path('.')) -> Path: ...\n",
            "pathlib",
        ),
        (
            "lazy from pathlib import Path\nroot: tuple[Path, Path.cwd()]\n",
            "pathlib",
        ),
        ("from pathlib import PurePath, Path\n", "pathlib"),
        ("import pathlib\n", "pathlib"),
        ("import tokenize\n", "tokenize"),
        ("from .. import shell\n", "app"),
        ("from ..shell import run\n", "app.shell"),
        ("from app import shell\n", "app"),
        ("import app\n", "app"),
        ("import httpx\n", "httpx"),
        ("import collectionsx\n", "collectionsx"),
        ("from xml.parsers import expat, other\n", "xml.parsers"),
        ("import xml.parsers\n", "xml.parsers"),
        ("import markdown_itx\n", "markdown_itx"),
        ("from random import choice\n", "random"),
        ("import pydantic\n", "pydantic"),
        ("from pydantic import BaseModel\n", "pydantic"),
        ("from std.codec import as_type\n", "std.codec"),
        ("from std import codec\n", "std"),
        ("from std.runtime import run\n", "std.runtime"),
        ("from std import runtime\n", "std"),
    ),
)
def test_impure_imports(code: str, module: str) -> None:
    assert findings(code) == (f"1:1: PUR001 {imports(module)}",)


def test_only_the_type_checking_branch_is_exempt() -> None:
    assert findings("if CHECKING:\n    import os\n") == (
        f"2:5: PUR001 {imports('os')}",
    )
    assert findings("if TYPE_CHECKING:\n    pass\nelse:\n    import os\n") == (
        f"4:5: PUR001 {imports('os')}",
    )


def test_relative_imports_from_a_package() -> None:
    assert (
        findings("from . import x\n", PurePosixPath("src/app/core/__init__.py"))
        == ()
    )
    assert findings(
        "from .. import x\n", PurePosixPath("src/app/core/__init__.py")
    ) == (f"1:1: PUR001 {imports('app')}",)


@pytest.mark.parametrize(
    ("code", "taken"),
    FrozenList(
        ("def f(x: Callable[[], int]) -> None: ...\n", "Callable"),
        ("def f(**x: IO[str]) -> None: ...\n", "IO"),
        ("def f(x: Iterable[IO[str]]) -> None: ...\n", "IO"),
        ("def f(x: Iterable[Callable[[], int]]) -> None: ...\n", "Callable"),
        ("def f(x: AsyncIterator[int]) -> None: ...\n", "AsyncIterator"),
        (
            "def f(x: AsyncGenerator[int, None]) -> None: ...\n",
            "AsyncGenerator",
        ),
        ("def f(x: 'type[int]') -> None: ...\n", "type"),
        ("def f[T: AsyncIterable[int]](x: T) -> None: ...\n", "AsyncIterable"),
        ("def __init__(x: Awaitable[int]) -> None: ...\n", "Awaitable"),
    ),
)
def test_functions_take_only_data(code: str, taken: str) -> None:
    declaration, _, _ = code.partition("(")
    _, signature, *_ = declaration.split()
    name, _, _ = signature.partition("[")
    assert findings(code) == (
        f"1:1: PUR003 `{name}` takes `{taken}`; {ONLY_DATA}",
    )


@pytest.mark.parametrize(
    "code",
    FrozenList(
        "def f(*, x: Iterable[int]) -> None: ...\n",
        "def f(x, /, y: typing.Iterator[int]) -> None: ...\n",
        "def f(*x: Generator[int, None, None]) -> None: ...\n",
        "def f[T: Iterable[int]](x: T) -> None: ...\n",
    ),
)
def test_public_functions_can_read_synchronous_value_streams(code: str) -> None:
    assert findings(code) == ()


@pytest.mark.parametrize(
    "stream", FrozenList("Iterable", "Iterator", "Generator")
)
def test_record_fields_reject_synchronous_streams(stream: str) -> None:
    code = f"@record\nclass Report:\n    values: {stream}[int]\n"
    assert findings(code) == (
        f"3:5: PUR003 `values` takes `{stream}`; {ONLY_DATA}",
    )


def test_classes_and_fields_take_only_data() -> None:
    code = (
        "class Engine[T: Callable[[], int]]:\n"
        "    clock: Callable[[], int]\n"
        "    _cache: Callable[[], int]\n"
        "    def run(self, f: Coroutine) -> None: ...\n"
        "    def _hidden(self, f: Callable) -> None: ...\n"
        "class _Private:\n"
        "    clock: Callable[[], int]\n"
        "x: Callable[[], int] = f\n"
    )
    assert findings(code) == (
        f"1:1: PUR003 `Engine` takes `Callable`; {ONLY_DATA}",
        f"2:5: PUR003 `clock` takes `Callable`; {ONLY_DATA}",
        f"4:5: PUR003 `run` takes `Coroutine`; {ONLY_DATA}",
    )


def test_ports_defined_in_the_core() -> None:
    texts = FrozenOrderedDict.of({
        "pyproject.toml": PYPROJECT,
        "src/app/core/ports.py": (
            "class Store(Protocol): ...\n"
            "class Repo(abc.ABC): ...\n"
            "class Meta(metaclass=ABCMeta): ...\n"
            "class Data(Base, metaclass=Other): ...\n"
        ),
        "src/app/core/use.py": (
            "def a(s: Store, r: 'Repo') -> None: ...\n"
            "def b(m: Sequence[Meta], d: Data) -> None: ...\n"
        ),
    })
    outcome = checked(
        (
            PurePosixPath("src/app/core/ports.py"),
            PurePosixPath("src/app/core/use.py"),
        ),
        texts,
    )
    assert FrozenList.of(outcome.lines) == (
        f"src/app/core/use.py:1:1: PUR003 `a` takes `Store`; {ONLY_DATA}",
        f"src/app/core/use.py:1:1: PUR003 `a` takes `Repo`; {ONLY_DATA}",
        f"src/app/core/use.py:2:1: PUR003 `b` takes `Meta`; {ONLY_DATA}",
        "Found 3 issues",
    )


def test_a_callback_protocol_is_not_a_port() -> None:
    texts = FrozenOrderedDict.of({
        "pyproject.toml": PYPROJECT,
        "src/app/core/ports.py": (
            "class Judge(Protocol):\n"
            "    @staticmethod\n"
            "    def __call__(root: str, /, *, scope: str) -> bool: ...\n"
            "class Store(Protocol):\n"
            "    def __call__(self) -> None: ...\n"
            "    def save(self) -> None: ...\n"
        ),
        "src/app/core/use.py": "def a(j: Judge, s: Store) -> None: ...\n",
    })
    outcome = checked(
        (
            PurePosixPath("src/app/core/ports.py"),
            PurePosixPath("src/app/core/use.py"),
        ),
        texts,
    )
    assert FrozenList.of(outcome.lines) == (
        f"src/app/core/use.py:1:1: PUR003 `a` takes `Store`; {ONLY_DATA}",
        "Found 1 issues",
    )


@pytest.mark.parametrize(
    "declaration",
    FrozenList(
        "class Probes(Service[ProbesPort]): ...",
        "probes = capability(ProbesPort)",
        "class Probes: ...\nprobes = capability(Probes, ProbesPort)",
    ),
)
def test_only_a_std_effect_step_can_take_a_declared_port(
    declaration: str,
) -> None:
    ports_path = "src/app/core/probes.py"
    steps_path = "src/app/core/steps.py"
    ports = (
        "from typing import Protocol\n"
        "from std.capabilities import capability\n"
        "from std.effect import Effect, Service\n"
        "class ProbesPort(Protocol):\n"
        "    def answer(self, request: str) -> Effect[bool]: ...\n"
        "class OtherPort(Protocol): ...\n"
        f"{declaration}\n"
    )
    steps = (
        "from .probes import ProbesPort as Port, OtherPort\n"
        "from std.effect import Effect as Work\n"
        "class Effect: ...\n"
        "def asked(probes: 'Port', request: str) -> Work[bool]:\n"
        "    return probes.answer(request)\n"
        "def plain(probes: Port) -> bool: ...\n"
        "def impostor(probes: Port) -> Effect: ...\n"
        "def unrelated(probes: OtherPort) -> Work[bool]: ...\n"
        "def nested(probes: tuple[Port]) -> Work[bool]: ...\n"
        "class Worker:\n"
        "    probes: Port\n"
    )
    outcome = checked(
        (PurePosixPath(ports_path), PurePosixPath(steps_path)),
        FrozenOrderedDict.of({
            "pyproject.toml": PYPROJECT,
            ports_path: ports,
            steps_path: steps,
        }),
    )
    assert FrozenList.of(
        (finding.line, finding.rule) for finding in outcome.findings
    ) == (
        (6, "PUR003"),
        (7, "PUR003"),
        (8, "PUR003"),
        (9, "PUR003"),
        (11, "PUR003"),
    )


def test_each_forbidden_type_is_reported_once() -> None:
    code = (
        "def f(a: Callable, b: Callable, c: AsyncIterable) -> Callable: ...\n"
    )
    assert findings(code) == (
        f"1:1: PUR003 `f` takes `Callable`; {ONLY_DATA}",
        f"1:1: PUR003 `f` takes `AsyncIterable`; {ONLY_DATA}",
    )


def test_async_anywhere_in_the_core() -> None:
    code = "async def _f() -> None: ...\ndef g() -> None:\n    async def h() -> None: ...\n"
    assert findings(code) == (
        f"1:1: PUR003 `_f` is async; {ASYNC}",
        f"3:5: PUR003 `h` is async; {ASYNC}",
    )


def test_findings_sort_by_position() -> None:
    code = "async def f() -> None: ...\nimport os\n"
    assert FrozenList.of(
        code
        for _, code, _ in (line.split(maxsplit=2) for line in findings(code))
    ) == ("PUR003", "PUR001")


IMPURE: Final = (
    "import attrs\nimport attrs.x\nimport attrsx\nimport os\n"
    "async def f() -> None: ...\n"
)
API: Final = "def f(a: Callable) -> None: ...\nasync def g() -> None: ...\n"


def codes(code: str, exceptions: str | None) -> OrderedSequence[str]:
    found = findings(code, PurePosixPath("src/app/core/m.py"), exceptions)
    return FrozenList.of(
        code
        for _, code, _ in (
            line.split(maxsplit=2)
            for line in found
            if not line.startswith("exceptions.toml")
        )
    )


def imported_modules(exceptions: str | None) -> OrderedSequence[str]:
    found = findings(IMPURE, PurePosixPath("src/app/core/m.py"), exceptions)
    return FrozenList.of(
        module
        for _, module, _ in (
            line.split("`", maxsplit=2) for line in found if " PUR001 " in line
        )
    )


def test_no_exceptions_file_covers_nothing() -> None:
    assert imported_modules(None) == ("attrs", "attrs.x", "attrsx", "os")
    assert codes(API, None) == ("PUR003", "PUR003")


@pytest.mark.parametrize(
    ("glob", "rule", "kept"),
    FrozenList(
        ("src/app/core/m.py", "PUR001:attrs", ("attrsx", "os")),
        ("src/app/core/*.py", "PUR001:attrs.x", ("attrs", "attrsx", "os")),
        ("src/app/core/*.py", "PUR001", ()),
        ("other.py", "PUR001:attrs", ("attrs", "attrs.x", "attrsx", "os")),
        ("src/**", "PUR003:attrs", ("attrs", "attrs.x", "attrsx", "os")),
    ),
)
def test_a_module_exception_covers_the_module_and_its_submodules(
    glob: str,
    rule: str,
    kept: OrderedSequence[str],
) -> None:
    assert imported_modules(entry(glob, rule=rule)) == kept


@pytest.mark.parametrize(
    ("glob", "rule", "kept"),
    FrozenList(
        ("src/**", "PUR003", ()),
        ("tests/**", "PUR003", ("PUR003", "PUR003")),
        ("src/**", "PUR003:f", ("PUR003", "PUR003")),
        ("src/**", "PUR001", ("PUR003", "PUR003")),
    ),
)
def test_a_bare_rule_covers_its_findings_in_matching_paths(
    glob: str,
    rule: str,
    kept: OrderedSequence[str],
) -> None:
    assert codes(API, entry(glob, rule=rule)) == kept


def test_a_bare_rule_leaves_other_rules() -> None:
    assert codes(IMPURE, entry("src/**", rule="PUR003")) == ("PUR001",) * 4
    assert codes(IMPURE, entry("src/**", rule="PUR003:g")) == (
        *("PUR001",) * 4,
        "PUR003",
    )


def test_summary() -> None:
    texts = FrozenOrderedDict.of({
        "pyproject.toml": PYPROJECT,
        "src/app/core/m.py": "import os\n",
    })
    outcome = checked((PurePosixPath("src/app/core/m.py"),), texts)
    *_, summary = outcome.lines
    assert summary == "Found 1 issues"
    assert outcome.status == 1
    clean = checked(
        (PurePosixPath("src/app/core/m.py"),),
        texts | FrozenOrderedDict.of({"src/app/core/m.py": ""}),
    )
    assert FrozenList.of(clean.lines) == ("All checks passed",)
    assert clean.status == 0


def test_unparseable_string_annotations_are_skipped() -> None:
    assert findings("def f(x: 'not valid(', y: 'Callable') -> None: ...\n") == (
        f"1:1: PUR003 `f` takes `Callable`; {ONLY_DATA}",
    )


def test_both_variadic_parameters_are_read() -> None:
    assert findings(
        "def f(*a: Callable, **k: AsyncIterable) -> None: ...\n"
    ) == (
        f"1:1: PUR003 `f` takes `Callable`; {ONLY_DATA}",
        f"1:1: PUR003 `f` takes `AsyncIterable`; {ONLY_DATA}",
    )


def test_deep_relative_imports_stay_in_the_core() -> None:
    assert (
        findings(
            "from .. import x\n", PurePosixPath("src/app/core/sub/deep/m.py")
        )
        == ()
    )


def test_mangled_names_are_private() -> None:
    code = "class A:\n    def __hidden(self, f: Callable) -> None: ...\n"
    assert findings(code) == ()


def test_a_bad_string_annotation_does_not_hide_the_rest() -> None:
    assert findings("def f(x: Mapping['bad(', Callable]) -> None: ...\n") == (
        f"1:1: PUR003 `f` takes `Callable`; {ONLY_DATA}",
    )


def test_syntax_errors_name_the_file() -> None:
    texts = FrozenOrderedDict.of({
        "pyproject.toml": PYPROJECT,
        "src/app/core/m.py": "def (:\n",
    })
    with pytest.raises(SyntaxError) as error:
        _ = checked((PurePosixPath("src/app/core/m.py"),), texts)
    assert error.value.filename == "src/app/core/m.py"


def test_completed_purity_reports_stale_exceptions() -> None:
    found = findings("", exceptions=entry("**/*.py", rule="PUR001:attrs"))
    assert any(
        "exceptions.toml (**/*.py, PUR001:attrs)" in line for line in found
    )


def test_a_dependency_s_declared_core_is_trusted() -> None:
    code = "from lib.core import x\nfrom lib.shell import y\n"
    outcome = purity_run(
        PYPROJECT,
        FrozenOrderedDict.of({PurePosixPath("src/app/core/m.py"): code}),
        load(None),
        ("lib.core",),
    )
    assert outcome.lines[:-1] == (
        f"src/app/core/m.py:2:1: PUR001 {imports('lib.shell')}",
    )


def listed(pure: str, code: str, trusted: Iterable[str] = ()) -> Outcome:
    return purity_run(
        f"{PYPROJECT}\n[tool.standards]\npure = {pure}\n",
        FrozenOrderedDict.of({PurePosixPath("src/app/core/m.py"): code}),
        load(None),
        trusted,
    )


def test_a_module_the_project_names_pure_passes_with_no_exception() -> None:
    outcome = listed('["attrs"]', "import attrs.x\nfrom attrs import y\n")
    assert FrozenList.of(outcome.lines) == ("All checks passed",)
    assert outcome.findings == ()


def listed_line(entry: str, reason: str) -> str:
    return (
        f"pyproject.toml:1:1: PUR002 `{entry}` in `[tool.standards] pure`"
        f" {reason}; fix: remove it from the list"
    )


def test_the_pure_list_names_where_an_entry_is_already_covered() -> None:
    outcome = listed(
        '["collections.abc", "app.core.x", "lib.core", "attrs"]',
        "import attrs\n",
        ("lib",),
    )
    assert_lines_name_the_fix(outcome.lines[:-1])
    assert outcome.lines[:-1] == (
        listed_line(
            "collections.abc",
            "is pure already: the `PURE_MODULES` entry `collections` covers it",
        ),
        listed_line(
            "app.core.x",
            "is pure already: the project's core `app.core` covers it",
        ),
        listed_line(
            "lib.core",
            "is pure already: the dependency core `lib` covers it",
        ),
    )


def test_a_pure_entry_no_core_module_imports_is_stale() -> None:
    outcome = listed('["attrs", "cattrs"]', "from attrs import y\n")
    assert outcome.lines[:-1] == (
        listed_line("cattrs", "is stale: no core module imports it"),
    )
