from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from standards_testkit.helpers import load
from standards_testkit.shells import context
from standards_testkit.worktrees import write
from std.collections import FrozenOrderedDict
lazy from std.collections import OrderedMapping

from standards_python.languages.sourced import available, project_index
from standards_python.rules import std_api, symbol_rules

FILE: Final = PurePosixPath("src/app/reader.py")
PACKAGE: Final = FrozenOrderedDict.of({
    "std/__init__.py": "",
    "std/record.py": "def record(cls): ...\n",
})


def diagnostics(
    root: Path,
    source: str,
    *,
    rule: str,
    files: OrderedMapping[str, str],
    exceptions: str = "",
) -> Iterator[str]:
    write(root, files=PACKAGE | FrozenOrderedDict.of(files))
    provided = available(
        context(root), role=None, requested=std_api.SYMBOL_APIS
    )
    outcome = symbol_rules.run(
        root,
        sources=FrozenOrderedDict.of({FILE: source}),
        exceptions=load(exceptions),
        index=project_index(root),
        policy=symbol_rules.Policy(provided=provided),
    )
    return (item.message for item in outcome.findings if item.rule == rule)
