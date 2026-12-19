from ast import (
    AST,
    AsyncFunctionDef,
    Call,
    Constant,
    Dict,
    FunctionDef,
    Module,
    walk,
)
from dataclasses import replace
from functools import partial
from pathlib import PurePosixPath
from typing import Final
lazy from ast import expr
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from checks.base.imports import source
from checks.base.items import item_at
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.result import Ok
lazy from checks.base.exceptions import RuleId

from standards_python.rules.catalog import (
    DIRECT_TEST_ENTROPY,
    HYPOTHESIS_PROFILE,
    HYPOTHESIS_SEED,
)
from standards_python.rules.data_index import reference
from standards_python.rules.direct_io import Scope, scan
from standards_python.rules.items import parsed_module
from standards_python.rules.source import Finding, guided_finding
lazy from standards_python.rules.data_index import Bindings

GUIDANCE: Final = FrozenOrderedDict.of({
    HYPOTHESIS_PROFILE: Guided(
        note=(
            "use round-trip, idempotence and metamorphic properties for pure"
            " core logic, test the shell with examples at its seam, and"
            " leave draw settings to the active Hypothesis profile"
        ),
        topic=Topic.TESTS,
    ),
    HYPOTHESIS_SEED: Guided(
        note="commit the input as a Hypothesis `@example`",
        topic=Topic.TESTS,
    ),
    DIRECT_TEST_ENTROPY: Guided(
        note="use a Hypothesis strategy, fixed test data or a controlled clock",
        topic=Topic.TESTS,
    ),
})
OWNED_SETTINGS: Final = FrozenOrderedSet((
    "database",
    "deadline",
    "derandomize",
    "max_examples",
))
ENTROPY_APIS: Final = FrozenOrderedSet((
    "datetime.date.today",
    "datetime.datetime.now",
    "datetime.datetime.today",
    "datetime.datetime.utcnow",
    "os.urandom",
    "secrets.SystemRandom",
    "secrets.choice",
    "secrets.randbelow",
    "secrets.randbits",
    "secrets.token_bytes",
    "secrets.token_hex",
    "secrets.token_urlsafe",
    "time.time",
    "time.time_ns",
    "uuid.uuid1",
    "uuid.uuid4",
    "uuid.uuid6",
    "uuid.uuid7",
    *(
        f"random.{name}"
        for name in (
            "SystemRandom",
            "betavariate",
            "binomialvariate",
            "choice",
            "choices",
            "expovariate",
            "gammavariate",
            "gauss",
            "getrandbits",
            "lognormvariate",
            "normalvariate",
            "paretovariate",
            "randbytes",
            "randint",
            "random",
            "randrange",
            "sample",
            "shuffle",
            "triangular",
            "uniform",
            "vonmisesvariate",
            "weibullvariate",
        )
    ),
))


def literal_keywords(node: expr) -> Iterator[tuple[str, expr]]:
    match node:
        case Dict():
            pass
        case _:
            return
    values = iter(node.values)
    for key in node.keys:
        value = next(values)
        match key:
            case Constant(value=str() as name):
                yield name, value
            case None:
                yield from literal_keywords(value)
            case _:
                pass


def settings_keywords(call: Call) -> Iterator[tuple[str, expr]]:
    for parent in call.args[:1]:
        yield "parent", parent
    for keyword in call.keywords:
        if keyword.arg is None:
            yield from literal_keywords(keyword.value)
        else:
            yield keyword.arg, keyword.value


def setting_overrides(call: Call, *, bindings: Bindings) -> Iterator[str]:
    for name, value in settings_keywords(call):
        if name in OWNED_SETTINGS:
            yield name
            continue
        match name, value:
            case "parent", Call(func=callee) if (
                reference(callee, bindings=bindings) == "hypothesis.settings"
            ):
                yield from setting_overrides(value, bindings=bindings)
            case _:
                pass


def decorator_rule(
    node: expr,
    *,
    bindings: Bindings,
) -> tuple[RuleId, str] | None:
    callee = node.func if isinstance(node, Call) else node
    match reference(callee, bindings=bindings):
        case "hypothesis.seed":
            return HYPOTHESIS_SEED, "the test sets its own Hypothesis seed"
        case "hypothesis.settings" if isinstance(node, Call):
            overrides = FrozenOrderedSet(
                setting_overrides(node, bindings=bindings)
            )
            if overrides:
                return (
                    HYPOTHESIS_PROFILE,
                    f"the test overrides the Hypothesis profile with {', '.join(overrides)}",
                )
        case _:
            pass
    return None


def unseeded_random(node: Call) -> bool:
    seeds = (*node.args, *(keyword.value for keyword in node.keywords))
    return not seeds or any(
        isinstance(seed, Constant) and seed.value is None for seed in seeds
    )


def input_rule(node: Call, *, bindings: Bindings) -> tuple[RuleId, str] | None:
    name = reference(node.func, bindings=bindings)
    if name in ENTROPY_APIS or (
        name == "random.Random" and unseeded_random(node)
    ):
        return (
            DIRECT_TEST_ENTROPY,
            f"`{name}` supplies a nondeterministic test input",
        )
    return None


def diagnostic(
    node: expr,
    *,
    judged: tuple[RuleId, str],
    scope: Scope,
) -> Finding:
    rule, message = judged
    guide = next(
        guide for defined, guide in GUIDANCE.items() if defined == rule
    )
    return replace(
        guided_finding(node, rule=rule, message=message, guide=guide),
        item=item_at(scope.names),
    )


def judge(
    node: AST,
    scope: Scope,
    *,
    decorators: OrderedSet[expr],
) -> Iterator[Finding]:
    match node:
        case expr() if (node in decorators) and (
            judged := decorator_rule(node, bindings=scope.bindings)
        ):
            yield diagnostic(node, judged=judged, scope=scope)
        case _:
            pass
    match node:
        case Call() if judged := input_rule(node, bindings=scope.bindings):
            yield diagnostic(node, judged=judged, scope=scope)
        case _:
            pass


def findings(tree: Module, *, path: PurePosixPath) -> Iterator[Finding]:
    decorators = FrozenOrderedSet(
        decorator
        for node in walk(tree)
        if isinstance(node, FunctionDef | AsyncFunctionDef)
        for decorator in node.decorator_list
    )
    return scan(
        tree,
        scope=Scope(
            bindings=FrozenOrderedDict(),
            names=FrozenList(source(path).module.parts),
            judge=partial(judge, decorators=decorators),
        ),
    )


def file_findings(text: str, *, path: PurePosixPath) -> Iterator[Finding]:
    match parsed_module(text, filename=path.as_posix()):
        case Ok(tree):
            yield from findings(tree, path=path)
        case _:
            return
