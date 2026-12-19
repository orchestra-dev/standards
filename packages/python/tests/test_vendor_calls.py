from pathlib import PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import entry, load
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSequence,
)

from standards_python.languages.python import STANDARD_MODULES
from standards_python.rules.vendor_calls import own_packages, run
from tests.texts import loaded

PYPROJECT: Final = """
[tool.importlinter]
root_package = "app"

[[tool.importlinter.contracts]]
type = "layers"
containers = ["app"]
layers = ["shell", "core"]

[tool.uv.sources]
app-runtime = { path = "../runtime" }
"""
SHELL: Final = PurePosixPath("src/app/shell/example.py")
CORE: Final = PurePosixPath("src/app/core/example.py")


def reported(
    code: str,
    *,
    path: PurePosixPath = SHELL,
    exceptions: str = "",
) -> OrderedSequence[int | None]:
    outcome = run(
        loaded(PYPROJECT),
        sources=FrozenOrderedDict.of({path: code}),
        exceptions=load(exceptions),
        standard=STANDARD_MODULES,
    )
    return FrozenList(finding.line for finding in outcome.findings)


def guarded(body: str) -> str:
    return f"import vendor\ndef read():\n    {body}\n"


@pytest.mark.parametrize(
    "body",
    FrozenList((
        "return vendor.read()",
        "try:\n        return vendor.read()\n    finally:\n        cleanup()",
        "try:\n        work()\n    except vendor.ReadError:\n        return vendor.read()",
        (
            "try:\n        work()\n    except vendor.ReadError:\n        return 0"
            "\n    else:\n        return vendor.read()"
        ),
        (
            "try:\n        def nested():\n            return vendor.read()"
            "\n    except vendor.ReadError:\n        return 0"
        ),
    )),
)
def test_a_vendor_call_outside_a_handled_try_is_reported(body: str) -> None:
    assert reported(guarded(body))


@pytest.mark.parametrize(
    "body",
    FrozenList((
        "try:\n        return vendor.read()\n    except ValueError:\n        log()",
        (
            "try:\n        return vendor.read()\n    except vendor.ReadError:"
            "\n        return 0"
        ),
        (
            "try:\n        return vendor.read()\n    except ValueError as err:"
            "\n        raise ReadError(cause=err) from err"
        ),
        (
            "try:\n        def nested(value=vendor.read()):\n            return"
            " value\n    except vendor.ReadError:\n        return 0"
        ),
    )),
)
def test_a_vendor_call_inside_a_handled_try_passes(body: str) -> None:
    assert not reported(guarded(body))


def test_only_the_decorated_body_handles_the_vendor_failure() -> None:
    code = (
        "from std.result import catching as catches\n"
        "import vendor\n"
        "@catches(ValueError)\n"
        "def read():\n"
        "    def later():\n"
        "        return vendor.deferred()\n"
        "    return vendor.read()\n"
    )
    assert reported(code) == (6,)


@pytest.mark.parametrize(
    "code",
    FrozenList((
        'import vendor\nif __name__ == "__main__":\n    vendor.main()\n',
        "import json\ndef read(text):\n    return json.loads(text)\n",
        "from app.core import parsed\ndef read(text):\n    return parsed(text)\n",
        "from app_runtime import Ok\ndef read(text):\n    return Ok(text)\n",
        "from .core import parsed\ndef read(text):\n    return parsed(text)\n",
    )),
)
def test_the_standard_library_own_packages_and_the_entry_point_pass(
    code: str,
) -> None:
    assert not reported(code)


@pytest.mark.parametrize(
    "code",
    FrozenList((
        "import vendor\nCONFIG = vendor.config(extra=1)\n",
        "import vendor\n@vendor.decorate(1)\ndef read():\n    return 0\n",
        "import vendor\nclass Wire:\n    name: str = vendor.field(alias='a')\n",
        "import vendor\ndef read(value=vendor.default()):\n    return value\n",
    )),
)
def test_a_vendor_call_made_while_declaring_passes(code: str) -> None:
    assert not reported(code)


@pytest.mark.parametrize(
    "code",
    FrozenList((
        "import vendor\nclass Wire:\n    def read(self):\n        return vendor.read()\n",
        "import vendor\ndef make():\n    @vendor.decorate(1)\n    def read():\n        return 0\n",
        "import vendor\nREAD = lambda: vendor.read()\n",
    )),
)
def test_a_vendor_call_made_when_a_function_runs_is_reported(code: str) -> None:
    assert reported(code)


def test_a_vendor_call_reached_by_an_imported_name_is_reported() -> None:
    assert reported(
        "from vendor.io import read as fetch\ndef read():\n    return fetch()\n",
    ) == (3,)


@pytest.mark.parametrize(
    ("imported", "call"),
    FrozenList((
        (
            "from mcp.server.mcpserver import MCPServer",
            'MCPServer("librarian")',
        ),
        (
            "from mcp.server.mcpserver import MCPServer as Server",
            'Server(name="librarian")',
        ),
        ("import mcp.server.mcpserver as sdk", 'sdk.MCPServer("librarian")'),
    )),
)
def test_a_fixed_mcp_server_name_uses_the_reviewed_defaults(
    imported: str,
    call: str,
) -> None:
    assert not reported(f"{imported}\ndef build():\n    return {call}\n")


@pytest.mark.parametrize(
    ("imported", "call"),
    FrozenList((
        ("from other import MCPServer", 'MCPServer("librarian")'),
        (
            "from mcp.server.mcpserver import MCPServer",
            'MCPServer("librarian", port="bad")',
        ),
        (
            "from mcp.server.mcpserver import MCPServer",
            'MCPServer("librarian", log_level="bad")',
        ),
        (
            "from mcp.server.mcpserver import MCPServer",
            "MCPServer(server_name)",
        ),
        (
            "from mcp.server.mcpserver import MCPServer",
            'MCPServer("librarian", **settings)',
        ),
    )),
)
def test_other_vendor_calls_still_require_a_guard(
    imported: str,
    call: str,
) -> None:
    assert reported(f"{imported}\ndef build():\n    return {call}\n") == (3,)


def test_a_shadowed_mcp_server_does_not_receive_the_exemption() -> None:
    assert reported(
        """\
from mcp.server.mcpserver import MCPServer
def build(MCPServer):
    return MCPServer("librarian")
""",
    ) == (3,)


def test_mcp_defaults_resolve_names_where_the_function_is_declared() -> None:
    assert not reported(
        """\
from mcp.server.mcpserver import MCPServer
def build():
    def read(MCPServer=MCPServer("librarian")):
        return MCPServer
    return read()
""",
    )


def test_a_class_binding_can_shadow_mcp_in_a_method_default() -> None:
    assert reported(
        """\
from mcp.server.mcpserver import MCPServer
def build():
    class Tools:
        MCPServer = alternative
        def read(self, server=MCPServer("librarian")):
            return server
    return Tools()
""",
    ) == (5,)


def test_a_vendor_call_in_the_core_is_left_to_purity() -> None:
    assert not reported(guarded("return vendor.read()"), path=CORE)


def test_a_vendor_call_in_test_support_is_left_to_the_tests() -> None:
    assert not reported(
        "from hypothesis import settings\nsettings.load_profile('fast')\n",
        path=PurePosixPath("src/app/shell/conftest.py"),
    )


def test_a_reviewed_boundary_is_excepted_by_its_path() -> None:
    assert not reported(
        guarded("return vendor.read()"),
        exceptions=entry(SHELL.as_posix(), rule="guarded-vendor-calls"),
    )


def test_own_packages_come_from_the_import_contracts_and_the_uv_sources() -> (
    None
):
    assert own_packages(loaded(PYPROJECT)) == FrozenOrderedSet((
        "app",
        "app_runtime",
    ))
