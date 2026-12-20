from dataclasses import field, fields
from typing import Annotated, Final, Literal, TypeIs, final

from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.record import record
from std.schema import Range

type PinName = Literal[
    "UV",
    "PYTHON",
    "NODE",
    "RUST",
    "NEXTEST",
    "SCCACHE",
    "DX",
    "CARGO_MUTANTS",
    "CARGO_MACHETE",
    "SCC",
    "RUFF",
    "BASEDPYRIGHT",
    "VULTURE",
    "IMPORT_LINTER",
    "AST_GREP",
    "OXLINT",
    "OXFMT",
    "OXLINT_TSGOLINT",
    "CLOUDFLARE_OXLINT_CONFIG",
    "TYPESCRIPT",
    "EFFECT_TSGO",
    "KNIP",
    "STRYKER",
    "VITEST",
    "EFFECT",
    "JSCPD",
    "ACTIONLINT",
    "SHELLCHECK",
]


PYTHON_TOOLS: Final = FrozenOrderedDict.of({
    "ACTIONLINT": "actionlint-py",
    "AST_GREP": "ast-grep-cli",
    "BASEDPYRIGHT": "basedpyright",
    "IMPORT_LINTER": "import-linter",
    "RUFF": "ruff",
    "SHELLCHECK": "shellcheck-py",
    "VULTURE": "vulture",
})


NPM_TOOLS: Final = FrozenOrderedDict[PinName, str]((
    ("CLOUDFLARE_OXLINT_CONFIG", "@cloudflare/oxlint-config"),
    ("EFFECT", "effect"),
    ("EFFECT_TSGO", "@effect/tsgo"),
    ("JSCPD", "jscpd"),
    ("KNIP", "knip"),
    ("OXFMT", "oxfmt"),
    ("OXLINT", "oxlint"),
    ("OXLINT_TSGOLINT", "oxlint-tsgolint"),
    ("STRYKER", "@stryker-mutator/core"),
    ("TYPESCRIPT", "typescript"),
    ("VITEST", "vitest"),
))


type Seconds = Annotated[int, Range(least=1)]


@final
@record
class Budgets:
    fast: Seconds
    slow: Seconds
    mutation: Seconds
    gate: Seconds


@final
@record
class Pins:
    budgets: Budgets
    UV: str
    PYTHON: str
    NODE: str
    RUST: str
    NEXTEST: str
    SCCACHE: str
    DX: str
    CARGO_MUTANTS: str
    CARGO_MACHETE: str
    SCC: str
    RUFF: str
    BASEDPYRIGHT: str
    VULTURE: str
    IMPORT_LINTER: str
    AST_GREP: str
    OXLINT: str
    OXFMT: str
    OXLINT_TSGOLINT: str
    CLOUDFLARE_OXLINT_CONFIG: str
    TYPESCRIPT: str
    EFFECT_TSGO: str
    KNIP: str
    STRYKER: str
    VITEST: str
    EFFECT: str
    JSCPD: str
    ACTIONLINT: str
    SHELLCHECK: str

    installs: FrozenOrderedDict[PinName, str] = field(
        default_factory=FrozenOrderedDict
    )

    def versions(self) -> FrozenOrderedDict[PinName, str]:
        return FrozenOrderedDict[PinName, str]((
            ("UV", self.UV),
            ("PYTHON", self.PYTHON),
            ("NODE", self.NODE),
            ("RUST", self.RUST),
            ("NEXTEST", self.NEXTEST),
            ("SCCACHE", self.SCCACHE),
            ("DX", self.DX),
            ("CARGO_MUTANTS", self.CARGO_MUTANTS),
            ("CARGO_MACHETE", self.CARGO_MACHETE),
            ("SCC", self.SCC),
            ("RUFF", self.RUFF),
            ("BASEDPYRIGHT", self.BASEDPYRIGHT),
            ("VULTURE", self.VULTURE),
            ("IMPORT_LINTER", self.IMPORT_LINTER),
            ("AST_GREP", self.AST_GREP),
            ("OXLINT", self.OXLINT),
            ("OXFMT", self.OXFMT),
            ("OXLINT_TSGOLINT", self.OXLINT_TSGOLINT),
            ("CLOUDFLARE_OXLINT_CONFIG", self.CLOUDFLARE_OXLINT_CONFIG),
            ("TYPESCRIPT", self.TYPESCRIPT),
            ("EFFECT_TSGO", self.EFFECT_TSGO),
            ("KNIP", self.KNIP),
            ("STRYKER", self.STRYKER),
            ("VITEST", self.VITEST),
            ("EFFECT", self.EFFECT),
            ("JSCPD", self.JSCPD),
            ("ACTIONLINT", self.ACTIONLINT),
            ("SHELLCHECK", self.SHELLCHECK),
        ))

    def version(self, pin: PinName) -> str:
        return next(
            version for name, version in self.versions().items() if name == pin
        )


PIN_NAMES: Final = FrozenOrderedSet(
    field.name
    for field in fields(Pins)
    if field.name not in {"installs", "budgets"}
)


def is_pin(name: str) -> TypeIs[PinName]:
    return name in PIN_NAMES
