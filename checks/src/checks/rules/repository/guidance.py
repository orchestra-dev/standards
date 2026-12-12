from typing import Final

from std.collections import FrozenOrderedDict

from checks.base.exceptions import (
    COMMENT,
    MARKDOWN,
    MODE,
    MUTATION,
    PARTS,
    RECORD_FORMAT,
    SHELL_SCRIPT,
    YAML_CONFIG,
    RuleId,
)
from checks.base.guidance import Guided, Topic
from checks.base.mutation import MUTATION_SCORE

GUIDED: Final[FrozenOrderedDict[RuleId, Guided]] = FrozenOrderedDict({
    RuleId(COMMENT): Guided(
        note=(
            "say what code means through its names, types and structure, and"
            " keep the reasoning behind it in the design docs, so source files"
            " carry only a licence header"
        ),
        topic=Topic.COMMENTS,
    ),
    RuleId(MODE): Guided(
        note=(
            "make a tracked file executable exactly when it starts with `#!/`:"
            " `git update-index --chmod=+x` for a script, `--chmod=-x` for the"
            " rest"
        ),
        topic=Topic.MODULES,
    ),
    RuleId(PARTS): Guided(
        note=(
            "place each tracked source file inside a part that `checks.toml`"
            " declares, or declare a `[[part]]` for its folder"
        ),
        topic=Topic.MODULES,
    ),
    RuleId(MARKDOWN): Guided(
        note=(
            "write behaviour as tests, names and types, research as a research"
            " issue, and agent skills under `.agents/skills`; keep the"
            " repository's few Markdown files within their line budgets"
        ),
        topic=Topic.TEXT,
    ),
    RuleId("workflows"): Guided(
        note=(
            "run one command a line with plain arguments in a workflow step,"
            " and move any logic into a Python script or command of the"
            " project that the step runs"
        ),
        topic=Topic.MODULES,
    ),
    RuleId("drift"): Guided(
        note=(
            "keep the tool configuration the standards ship exactly as shipped,"
            " and change a shipped setting in the standards"
        ),
        topic=Topic.MODULES,
    ),
    RuleId(RECORD_FORMAT): Guided(
        note=(
            "read and write a delimited record through a codec with a declared"
            " record type, in place of joining, splitting or trimming its text"
        ),
        topic=Topic.TEXT,
    ),
    RuleId(SHELL_SCRIPT): Guided(
        note="write a project's scripts in Python", topic=Topic.MODULES
    ),
    RuleId(YAML_CONFIG): Guided(
        note="write a project's configuration as TOML", topic=Topic.MODULES
    ),
    RuleId(MUTATION): Guided(
        note=(
            f"write tests that kill at least {MUTATION_SCORE}% of each"
            " function's counted mutants: assert the exact values and errors a function"
            " gives, not only that it ran"
        ),
        topic=Topic.TESTS,
    ),
})
