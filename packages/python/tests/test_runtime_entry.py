from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from standards_testkit.helpers import entry, load
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict
lazy from checks.base.values import Finding
lazy from std.collections import OrderedSequence

from standards_python.languages.sourced import indexed
from standards_python.rules.symbol_rules import run

PROGRAM: Final = PurePosixPath("app.py")
RULE: Final = "mcp-runtime-entry"
HEADER: Final = """\
from std.result import Ok
from mcp.server.mcpserver import MCPServer as Server
"""


def reported(
    text: str,
    *,
    root: Path,
    path: PurePosixPath = PROGRAM,
    exceptions: str = "",
) -> OrderedSequence[Finding]:
    judgment = run(
        root,
        sources=FrozenOrderedDict.of({path: text}),
        exceptions=load(exceptions),
        index=partial(indexed, root=root),
    )
    return FrozenList.of(
        item for item in judgment.findings if item.rule == RULE
    )


@pytest.mark.parametrize(
    "body",
    FrozenList(
        "Server('tools').run()",
        "def serve(server: Server):\n    server.run('stdio')",
        "server = Server('tools')\nserver.run(transport='stdio')",
        "import mcp.server as sdk\nsdk.MCPServer('tools').run()",
    ),
)
def test_stdio_startup_uses_the_async_sdk_entry(body: str) -> None:
    text = HEADER + body
    [found] = reported(text, root=Path.cwd())
    assert "run_stdio_async" in found.message
    assert "serve(server) > run" in found.message
    assert found.line == len(text.splitlines())


def test_a_factory_returning_the_sdk_server_identifies_its_launcher(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "mcp/server/mcpserver.py": "class MCPServer: ...\n",
            "servers.py": (
                "from mcp.server.mcpserver import MCPServer as Service\n"
                "def build(name: str) -> Service: ...\n"
            ),
        }),
    )
    text = (
        "from std.collections import FrozenList\n"
        "import servers as tools\n"
        "def launch():\n"
        "    tools.build('files').run()\n"
    )
    [found] = reported(text, root=tmp_path)
    assert found.line == 4
    waiver = entry("app.py", rule=RULE) + 'names = ["launch"]\n'
    assert not reported(text, root=tmp_path, exceptions=waiver)


@pytest.mark.parametrize(
    "body",
    FrozenList(
        "def start(server):\n    server.run()",
        "def start(Server):\n    Server('tools').run()",
        "server = Server('tools')\nserver = other\nserver.run()",
        "Server('tools').run('sse')",
        "Server('tools').run(transport=transport)",
        "Server('tools').run(**options)",
        "Server('tools').run_stdio_async()",
        "from another import MCPServer\nMCPServer('tools').run()",
        "def launch():\n    return factory().run()",
    ),
)
def test_only_a_proven_stdio_launcher_gets_guidance(body: str) -> None:
    assert not reported(HEADER + body, root=Path.cwd())


def test_an_sdk_client_without_std_and_a_runtime_test_are_outside_the_rule() -> (
    None
):
    text = "from mcp.server import MCPServer\nMCPServer('tools').run()\n"
    assert not reported(text, root=Path.cwd())
    assert not reported(
        "import std\n" + text,
        root=Path.cwd(),
        path=PurePosixPath("tests/test_client.py"),
    )
