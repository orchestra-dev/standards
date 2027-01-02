import re
from typing import Final

from checks.base.catalog import RULE_FAMILY, Family, Rule, catalog
from checks.base.exceptions import UNUSED
from checks.base.globs import declared_globs
from checks.base.sides import Files
from std.collections import FrozenList

from standards_typescript.rules.format_scopes import SCRIPTS

OXLINT_PLUGIN: Final = r"(?:@[\w-]+/[\w-]+|@[\w-]+|[\w-]+)"
OXLINT: Final = re.compile(rf"lint/({OXLINT_PLUGIN}/[\w-]+)")
TYPESCRIPT_CODE: Final = Files(
    files=declared_globs(FrozenList.of(f"**/*{suffix}" for suffix in SCRIPTS)),
    tests=declared_globs(("**/*.test.*", "**/*.spec.*")),
)
TYPESCRIPT_PURITY: Final = re.compile(
    r"purity:((?:@[\w.-]+/)?[\w.-]+(?:/[\w.-]+)*)",
)


def oxlint_rule(rule: str) -> str:
    found = OXLINT.fullmatch(rule)
    return found.group(1) if found else ""


TYPESCRIPT_RULES: Final = catalog(
    "typescript",
    entries=(
        Family(
            kind="oxlint",
            statement="Code passes the standards' oxlint rules.",
            pattern=OXLINT,
        ),
        Family(
            kind="purity",
            statement="The core imports no module that performs effects.",
            pattern=TYPESCRIPT_PURITY,
        ),
        Rule(kind=UNUSED, statement="No code is unused outside tests."),
        RULE_FAMILY,
    ),
)
