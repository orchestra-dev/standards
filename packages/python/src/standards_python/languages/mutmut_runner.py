import sys
from collections.abc import Container, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple

import libcst
import libcst.matchers
from libcst.metadata import (
    GlobalScope,
    MetadataWrapper,
    QualifiedName,
    QualifiedNameSource,
    Scope,
    ScopeProvider,
)
from mutmut.__main__ import cli
from mutmut.configuration import config
from mutmut.mutation import file_mutation
from mutmut.mutation.file_mutation import Mutation

if TYPE_CHECKING:
    from standards_python.languages import mutmut_coverage_runner
else:
    lazy import mutmut_coverage_runner


class Generated(NamedTuple):
    module: libcst.Module
    mutations: list[Mutation]
    ignored_classes: set[str]
    ignored_functions: set[str]


ASSERT_NEVER: Final = frozenset(
    QualifiedName(f"{module}.assert_never", QualifiedNameSource.IMPORT)
    for module in ("typing", "typing_extensions")
)


def boolean_subject(subject: libcst.BaseExpression) -> bool:
    match subject:
        case libcst.UnaryOperation(operator=libcst.Not()):
            return True
        case libcst.Comparison(
            comparisons=[libcst.ComparisonTarget(operator=operator)]
        ):
            return isinstance(operator, (libcst.Is, libcst.IsNot))
        case _:
            return False


def assertion_in(arm: libcst.MatchCase) -> libcst.Call | None:
    if (
        isinstance(arm.pattern, libcst.MatchAs)
        and arm.pattern.pattern is None
        and arm.pattern.name is None
        and isinstance(arm.body, libcst.IndentedBlock)
    ):
        match arm.body.body:
            case [
                libcst.SimpleStatementLine(
                    body=[
                        libcst.Expr(value=libcst.Call() as call),
                    ]
                )
            ]:
                return call
            case _:
                return None
    return None


def binding_names(call: libcst.Call) -> tuple[libcst.Name, libcst.Name] | None:
    match call.args:
        case [
            libcst.Arg(value=libcst.Name() as argument, keyword=None, star="")
        ]:
            match call.func:
                case libcst.Name() as callee:
                    return callee, argument
                case libcst.Attribute(value=libcst.Name() as module):
                    return module, argument
                case _:
                    return None
        case _:
            return None


def boolean_cases(arms: Iterable[libcst.MatchCase]) -> frozenset[str]:
    return frozenset(
        arm.pattern.value.value
        for arm in arms
        if isinstance(arm.pattern, libcst.MatchSingleton) and arm.guard is None
    )


def unreachable_arms(match_node: libcst.Match) -> Iterator[libcst.MatchCase]:
    boolean = boolean_subject(match_node.subject)
    return (
        arm
        for index, arm in enumerate(match_node.cases)
        if (isinstance(arm.guard, libcst.Name) and arm.guard.value == "False")
        or (
            boolean
            and arm.guard is None
            and boolean_cases(match_node.cases[:index]).issuperset((
                "True",
                "False",
            ))
        )
    )


def canonical(call: libcst.Call, scope: Scope) -> bool:
    bindings = binding_names(call)
    resolved = scope.get_qualified_names_for(call.func)
    return (
        bindings is not None
        and len(resolved) == 1
        and ASSERT_NEVER.issuperset(resolved)
        and all(
            assignment.scope is scope
            or isinstance(assignment.scope, GlobalScope)
            for binding in bindings
            for assignment in scope[binding.value]
        )
    )


def dead_assertions(
    module: libcst.Module,
) -> Iterator[tuple[libcst.MatchCase, libcst.Call]]:
    if not (
        proposed := frozenset(
            (arm, call)
            for match_node in libcst.matchers.findall(
                module, libcst.matchers.Match()
            )
            if isinstance(match_node, libcst.Match)
            for arm in unreachable_arms(match_node)
            if (call := assertion_in(arm))
        )
    ):
        return
    scopes = MetadataWrapper(module, unsafe_skip_copy=True).resolve(
        ScopeProvider
    )
    yield from (
        (arm, call)
        for arm, call in proposed
        if (scope := scopes.get(call)) and canonical(call, scope)
    )


def removed_assertion(
    before: libcst.CSTNode,
    after: libcst.CSTNode,
    *,
    arms: Container[libcst.MatchCase],
) -> bool:
    if not isinstance(before, libcst.Match) or not isinstance(
        after, libcst.Match
    ):
        return False
    if len(before.cases) != len(after.cases) + 1:
        return False
    return any(
        arm in arms
        and (*after.cases,)
        == (
            *before.cases[:index],
            *before.cases[index + 1 :],
        )
        for index, arm in enumerate(before.cases)
    )


def retained_mutations(
    module: libcst.Module,
    mutations: Iterable[Mutation],
) -> Iterator[Mutation]:
    assertions = frozenset(dead_assertions(module))
    arms = frozenset(arm for arm, _ in assertions)
    calls = frozenset(call for _, call in assertions)

    def included(mutation: Mutation) -> bool:
        before = mutation.original_node
        after = mutation.mutated_node
        return (
            before not in calls
            and not removed_assertion(before, after, arms=arms)
            and not wording_only(before, after)
        )

    return filter(included, mutations)


def wording_only(before: libcst.CSTNode, after: libcst.CSTNode) -> bool:
    return isinstance(before, libcst.SimpleString) and isinstance(
        after,
        libcst.SimpleString,
    )


def install() -> None:
    generate = file_mutation.create_mutations

    def create(
        filename: str,
        code: str,
        covered_lines: set[int] | None = None,
        coverage_excluded_lines: set[int] | None = None,
    ) -> Generated:
        generated = Generated(
            *generate(
                filename,
                code,
                covered_lines,
                coverage_excluded_lines,
            )
        )
        generated.mutations[:] = retained_mutations(
            generated.module,
            generated.mutations,
        )
        return generated

    file_mutation.create_mutations = create


class Option(NamedTuple):
    path: Path | None
    remaining: Sequence[str]


def option(args: Sequence[str], flag: str) -> Option:
    if args and args[0] == flag:
        return Option(path=Path(args[1]), remaining=args[2:])
    return Option(path=None, remaining=args)


def main(argv: Sequence[str]) -> None:
    separator = argv.index("--")
    plugin = option(argv[:separator], "--plugin")
    coverage = option(plugin.remaining, "--coverage")
    run = argv[separator + 1 :]
    config().do_not_mutate.extend(coverage.remaining)
    if plugin.path is not None:
        sys.path.insert(0, str(plugin.path.parent))
        config().pytest_add_cli_args.extend(("-p", plugin.path.stem))
    if coverage.path is not None:
        mutmut_coverage_runner.install(coverage.path, mutant_names=run[2:])
    install()
    cli(("run", *run))


if __name__ == "__main__":
    main(sys.argv[1:])
