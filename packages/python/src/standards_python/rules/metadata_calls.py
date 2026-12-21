from ast import Call, walk
from typing import Final
lazy from ast import Module
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from std.collections import FrozenOrderedDict

from standards_python.rules import std_api
from standards_python.rules.catalog import METADATA_PIPELINE
from standards_python.rules.source import Finding, guided_finding
lazy from standards_python.rules.local_values import LocalValues

GUIDE: Final = Guided(
    note=(
        "return a lazy std.files step. Use `path >> file_kind` or `path >> file_size`"
        " to follow links. Use `path >> file_stat(follow_symlinks=False)` for the"
        " link itself, including a dangling link. Set follow_symlinks=True to"
        " inspect the target. Read several fields from the same stat result."
        " Preserve the original OSError for missing or inaccessible files"
    ),
    topic=Topic.FUNCTIONS,
)
GUIDANCE: Final = FrozenOrderedDict.of({METADATA_PIPELINE: GUIDE})


def retired(call: Call, *, values: LocalValues) -> str | None:
    target = values.target(values.origin(call.func))
    if target in std_api.FILE_STEPS:
        return target
    takes_path = call.args or any(
        option.arg == "path" for option in call.keywords
    )
    return target if target == std_api.FILE_STAT and takes_path else None


def findings(tree: Module, *, values: LocalValues) -> Iterator[Finding]:
    for node in walk(tree):
        match node:
            case Call() if target := retired(node, values=values):
                yield guided_finding(
                    node,
                    rule=METADATA_PIPELINE,
                    message=f"`{target}` no longer takes a path argument",
                    guide=GUIDE,
                )
            case _:
                pass
