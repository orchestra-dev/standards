from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.languages.sourced import available, project_index
from standards_python.rules import std_api, symbol_rules

FILE: Final = PurePosixPath("src/app/shell/settings.py")
IMPORTS: Final = """\
from typing import TypedDict
from std.result import Ok as success, do
from std.codec import decode as check, Json as Wire
from std.record import record
from std.runtime import run as start
from std import codec, runtime, effect
from helpers import launch, config as Other

class Settings(TypedDict):
    jobs: int

Form = TypedDict("Form", {"name": str})

@record
class Model:
    name: str
"""
HELPERS: Final = """\
from typing import TypedDict
from std import runtime
class config(TypedDict):
    name: str

def launch(work):
    return runtime.run(work, core_limit=1)
"""
RUNTIME: Final = """\
def loaded(value):
    return start(success(value) >> check(Settings))
"""
BRIDGE: Final = """\
@do
def checked[T](value: object, schema: type[T]):
    text = yield from Wire.render(value)
    decoded = yield from Wire(schema).parse(text)
    return decoded
"""
API: Final = """\
class Json: ...
def decode(schema): ...
def validated(value, schema): ...
"""
RULE: Final = "validate-parsed-value"


def findings(
    root: Path,
    body: str,
    *,
    modules: tuple[str, str] = (HELPERS, API),
    path: PurePosixPath = FILE,
    exceptions: str = "",
) -> Iterator[int]:
    helpers, api = modules
    write(
        root,
        files=FrozenOrderedDict.of({
            "std/__init__.py": "",
            "std/codec.py": api,
            "std/runtime.py": "def run(work, **options): ...\n",
            "std/record.py": "def record(cls): ...\n",
            "std/result.py": "class Ok: ...\ndef do(fn): ...\n",
            "std/effect.py": "def do(work): ...\n",
            "helpers.py": helpers,
        }),
    )
    provided = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({path: IMPORTS + body}),
        exceptions=load(exceptions),
        index=project_index(root),
        policy=symbol_rules.Policy(provided=provided),
    )
    return (f.line or 0 for f in outcome.findings if f.rule == RULE)


@pytest.mark.parametrize(
    "source",
    FrozenList(
        RUNTIME,
        RUNTIME.replace("start(", "runtime.run(").replace(
            "check(Settings)", "codec.decode(Model)"
        ),
        RUNTIME.replace("Settings", "Form"),
        RUNTIME.replace("Settings", "Other"),
        RUNTIME.replace("start(", "launch("),
        "def parsed(rows): return (success(rows) >> check(Settings)) > start",
        "def parsed(values):\n    match (success(values) >> check(Model)) > runtime.run:\n        case value: return value",
        "def parsed(values): return start(success(values) >> check(str), core_limit=1)",
        "def parsed(values): return start(success(values) >> check(list[int]))",
        BRIDGE,
        BRIDGE.replace(
            "decoded = yield from Wire(schema).parse(text)\n    return decoded",
            "return (yield from Wire(Model).parse(text))",
        ),
    ),
)
def test_validates_one_value_without_running_a_pipeline(
    tmp_path: Path,
    source: str,
) -> None:
    [line] = findings(tmp_path, source)
    assert line > len(IMPORTS.splitlines())


@pytest.mark.parametrize(
    "source",
    FrozenList(
        RUNTIME.replace("start(", "hidden("),
        RUNTIME.replace("success(value)", "success(*value)"),
        RUNTIME.replace("check(Settings))", "check(Settings), core_limit=0)"),
        RUNTIME.replace(
            "check(Settings))", "check(Settings), environment=env)"
        ),
        "@record\nclass Packet:\n    def parse(self, raw): return raw\n"
        + RUNTIME.replace("Settings", "Packet"),
        RUNTIME.replace("def loaded(value)", "async def loaded(value)"),
        "@effect.do\n" + RUNTIME,
        RUNTIME.replace("loaded(value)", "loaded(value, start)"),
        RUNTIME.replace("loaded(value)", "loaded(value, success)"),
        RUNTIME.replace("loaded(value)", "loaded(value, check)"),
        RUNTIME.replace("loaded(value)", "loaded(value, Settings)"),
        RUNTIME.replace("check(Settings)", "check(Wire(Settings))"),
        RUNTIME.replace("check(Settings)", "check(codec.Toml)"),
        RUNTIME.replace("check(Settings)", "check(unknown)"),
        RUNTIME.replace("check(Settings)", "check(list[unknown])"),
        RUNTIME.replace("check(Settings)", "check(Settings) >> build"),
        RUNTIME.replace("success(value)", "value >> read(codec.Toml)"),
        RUNTIME.replace("success(value)", "success(value) >> normalize"),
        RUNTIME.replace(
            "start(success(value) >> check(Settings))",
            "success(value) >> check(Settings)",
        ),
        RUNTIME.replace("Settings", "Custom")
        + "\nclass Custom:\n    def parse(self,data): return data",
        "class Custom:\n    def parse(self,data): return data\n"
        + RUNTIME.replace("Settings", "Custom"),
        "def parse(text): return Wire(Settings).parse(text)",
        BRIDGE.replace("Wire.render", "report"),
        BRIDGE.replace("Wire.render(value)", "Wire.render(changed(value))"),
        BRIDGE.replace(".parse(text)", ".parse(another)"),
        BRIDGE.replace("Wire(schema)", "Wire(unknown)"),
        BRIDGE.replace("schema: type[T]", "schema"),
        BRIDGE.replace("return decoded", "return text, decoded"),
        BRIDGE.replace("return decoded", "return decoded == value"),
        BRIDGE.replace("Wire(schema)", "Codec(schema)"),
        BRIDGE.replace("value: object", "Wire, value: object"),
    ),
)
def test_other_semantics_keep_their_decoder(
    tmp_path: Path,
    source: str,
) -> None:
    assert not FrozenList.of(findings(tmp_path, source))


def test_wrapper_cannot_process_a_second_effect(tmp_path: Path) -> None:
    caller = RUNTIME.replace("start(", "launch(")
    different = HELPERS.replace(
        "runtime.run(work,", "runtime.run(work >> post,"
    )
    assert not FrozenList.of(
        findings(tmp_path, caller, modules=(different, API))
    )
    logged = HELPERS.replace("return runtime", "log(work)\n    return runtime")
    assert not FrozenList.of(findings(tmp_path, caller, modules=(logged, API)))


def test_respects_project_exports_and_source_side(tmp_path: Path) -> None:
    old = API.replace("validated", "previous")
    assert not FrozenList.of(
        findings(tmp_path, RUNTIME, modules=(HELPERS, old))
    )
    tests = PurePosixPath("tests/test_reader.py")
    assert not FrozenList.of(findings(tmp_path, RUNTIME, path=tests))
    assert not available(
        context(tmp_path), role="runtime", requested=std_api.SYMBOL_APIS
    )


def test_one_named_validation_can_keep_its_runtime(tmp_path: Path) -> None:
    note = entry(str(FILE), rule=RULE) + 'names = ["loaded"]\n'
    pair = RUNTIME + RUNTIME.replace("loaded", "other")
    [line] = findings(tmp_path, pair, exceptions=note)
    assert line == len((IMPORTS + pair).splitlines())


def test_sync_runner_can_delegate_the_same_work_to_a_thread(
    tmp_path: Path,
) -> None:
    caller = RUNTIME.replace("start(", "launch(")
    wrapper = HELPERS.replace(
        "    return runtime.run(work, core_limit=1)",
        """    from concurrent.futures import ThreadPoolExecutor
    if running():
        with ThreadPoolExecutor(max_workers=1) as worker:
            return worker.submit(runtime.run, work, core_limit=1).result()
    return runtime.run(work, core_limit=1)""",
    )
    [line] = findings(tmp_path, caller, modules=(wrapper, API))
    assert line == len((IMPORTS + caller).splitlines())
    other = wrapper.replace("runtime.run, work", "runtime.run, something")
    assert not FrozenList.of(findings(tmp_path, caller, modules=(other, API)))
