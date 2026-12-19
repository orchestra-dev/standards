from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.ast_grep import Match
from checks.base.items import UNNAMED
from standards_testkit.helpers import load
from std.collections import FrozenList, FrozenOrderedDict

from standards_python.rules.banned import run

PATH: Final = PurePosixPath("src/app/shell/vendors.py")


@pytest.mark.parametrize(
    ("source", "literal", "reported"),
    FrozenList((
        ("import pytest as pt\npt.main(args=[])", "[]", False),
        ("from pytest import main as launch\nlaunch([])", "[]", False),
        ("import pytest\npytest.main(None, [])", "[]", True),
        ("import pytest\npytest.main(plugins=[])", "[]", True),
        ("import pytest\ndef run(pytest):\n    pytest.main([])", "[]", True),
        (
            "import pytest\npytest = project_test_runner\npytest.main([])",
            "[]",
            True,
        ),
        (
            "import pytest\npytest.main = project_test_runner\npytest.main([])",
            "[]",
            True,
        ),
        ("import pygit2\nproject_call([])", "[]", True),
        ("import pygit2\nrepo.create_commit(a, b, c, d, e, [])", "[]", True),
        (
            "from app import Repository\nrepo = Repository(root)\nrepo.create_commit(a, b, c, d, e, [])",
            "[]",
            True,
        ),
        (
            "from pygit2 import Repository as Repo\nrepo = Repo(root)\nrepo.create_commit(a, b, c, d, e, [])",
            "[]",
            False,
        ),
        (
            "from pygit2 import Repository as Repo\nrepo = Repo(root)\nrepo = own_repo\nrepo.create_commit(a, b, c, d, e, [])",
            "[]",
            True,
        ),
        (
            "from pygit2 import init_repository\nrepo = init_repository(root)\nrepo.create_commit(a, b, c, d, e, [])",
            "[]",
            False,
        ),
        (
            "import pygit2 as git\ndef commit(repo: git.Repository):\n    repo.create_commit(a, b, c, d, e, [tip] if tip else ())",
            "[tip]",
            False,
        ),
        (
            "import pygit2 as git\ndef commit(repo: git.Repository):\n    repo.create_commit(a, b, c, d, [], parents)",
            "[]",
            True,
        ),
        ("import pygit2\nparents = []", "[]", True),
        ("import pytest\npytest.main([arg for arg in args])", "[arg", True),
        ("import pytest\npytest.main([[]])", "[]", True),
        (
            "from mcp.server.mcpserver import MCPServer as Server\nasync def request(server: Server):\n    await server.call_tool('read', arguments={**args})",
            "{**args}",
            False,
        ),
        (
            "from mcp.server.mcpserver import MCPServer\nserver = MCPServer('demo')\nserver.call_tool('read', {**args})",
            "{**args}",
            False,
        ),
        (
            "from mcp.server.mcpserver import MCPServer\nserver = MCPServer('demo')\nserver.call_tool('read', args, context={})",
            "{}",
            True,
        ),
        (
            "from app import MCPServer\nserver = MCPServer('demo')\nserver.call_tool('read', {})",
            "{}",
            True,
        ),
    )),
)
def test_only_a_concrete_vendor_argument_accepts_a_display(
    source: str, literal: str, *, reported: bool
) -> None:
    line = source.splitlines()[-1]
    match = Match(
        path=PATH,
        line=len(source.splitlines()),
        column=line.index(literal),
        rule="immutable-literals",
        message="mutable literal",
        item=UNNAMED,
    )
    outcome = run(
        FrozenList((match,)),
        sources=FrozenOrderedDict.of({PATH: source}),
        exceptions=load(None),
        standard=(),
    )
    assert len(outcome.findings) == int(reported)
