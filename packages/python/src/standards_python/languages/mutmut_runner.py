import sys
from argparse import ArgumentParser
from collections.abc import Callable, Iterator, Mapping, Sequence
from importlib import import_module
from pathlib import Path
from typing import Final

import libcst as cst
import libcst.matchers as m
from libcst.metadata import (
    GlobalScope,
    MetadataWrapper,
    QualifiedName,
    QualifiedNameProvider,
    QualifiedNameSource,
    ScopeProvider,
)
from mutmut.__main__ import cli
from mutmut.configuration import config
from mutmut.mutation import file_mutation
from mutmut.mutation.file_mutation import Mutation

type Mutations = tuple[cst.Module, list[Mutation], set[str], set[str]]
type Generator = Callable[
    [str, str, set[int] | None, set[int] | None],
    Mutations,
]

ASSERT_NEVER: Final = frozenset(
    QualifiedName(f"{module}.assert_never", QualifiedNameSource.IMPORT)
    for module in ("typing", "typing_extensions")
)


def boolean_subject(subject: cst.BaseExpression) -> bool:
    match subject:
        case cst.UnaryOperation(operator=cst.Not()):
            return True
        case cst.Comparison(
            comparisons=[cst.ComparisonTarget(operator=operator)]
        ):
            return isinstance(operator, (cst.Is, cst.IsNot))
        case _:
            return False


def assertion_in(arm: cst.MatchCase) -> cst.Call | None:
    if not m.matches(arm.pattern, m.MatchAs(pattern=None, name=None)):
        return None
    if not isinstance(arm.body, cst.IndentedBlock):
        return None
    match arm.body.body:
        case [
            cst.SimpleStatementLine(body=[cst.Expr(value=cst.Call() as call)])
        ]:
            return call
        case _:
            return None


def binding_names(call: cst.Call) -> tuple[cst.Name, cst.Name] | None:
    match call.args:
        case [cst.Arg(value=cst.Name() as argument, keyword=None, star="")]:
            match call.func:
                case cst.Name() as callee:
                    return callee, argument
                case cst.Attribute(value=cst.Name() as module):
                    return module, argument
    return None


def unreachable_arms(match_node: cst.Match) -> Iterator[cst.MatchCase]:
    covered: set[str] = set()
    boolean = boolean_subject(match_node.subject)
    for arm in match_node.cases:
        if (boolean and covered >= {"True", "False"} and arm.guard is None) or (
            isinstance(arm.guard, cst.Name) and arm.guard.value == "False"
        ):
            yield arm
        match arm:
            case cst.MatchCase(
                pattern=cst.MatchSingleton(value=value), guard=None
            ):
                covered.add(value.value)


def dead_assertions(module: cst.Module) -> Mapping[cst.MatchCase, cst.Call]:
    proposed = {
        arm: call
        for match_node in m.findall(module, m.Match())
        for arm in unreachable_arms(match_node)
        if (call := assertion_in(arm)) is not None
    }
    if not proposed:
        return {}
    wrapper = MetadataWrapper(module, unsafe_skip_copy=True)
    names = wrapper.resolve(QualifiedNameProvider)
    scopes = wrapper.resolve(ScopeProvider)
    return {
        arm: call
        for arm, call in proposed.items()
        if (name := names.get(call.func)) is not None
        and len(resolved := name() if callable(name) else name) == 1
        and resolved <= ASSERT_NEVER
        and (bindings := binding_names(call)) is not None
        and (scope := scopes.get(call)) is not None
        and all(
            assignment.scope is scope
            or isinstance(assignment.scope, GlobalScope)
            for binding in bindings
            for assignment in scope[binding.value]
        )
    }


def removed_assertion(
    before: cst.CSTNode,
    after: cst.CSTNode,
    *,
    arms: Mapping[cst.MatchCase, cst.Call],
) -> bool:
    if not isinstance(before, cst.Match) or not isinstance(after, cst.Match):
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


def filtered_mutations(
    generate: Generator,
    filename: str,
    code: str,
    covered_lines: set[int] | None = None,
    coverage_excluded_lines: set[int] | None = None,
) -> Mutations:
    module, mutations, classes, functions = generate(
        filename,
        code,
        covered_lines,
        coverage_excluded_lines,
    )
    arms = dead_assertions(module)
    calls = frozenset(arms.values())

    def retained(mutation: Mutation) -> bool:
        before = mutation.original_node
        after = mutation.mutated_node
        return (
            before not in calls
            and not removed_assertion(before, after, arms=arms)
            and not (
                isinstance(before, cst.SimpleString)
                and isinstance(after, cst.SimpleString)
            )
        )

    mutations[:] = filter(retained, mutations)
    return module, mutations, classes, functions


def install() -> None:
    generate = file_mutation.create_mutations

    def create(
        filename: str,
        code: str,
        covered_lines: set[int] | None = None,
        coverage_excluded_lines: set[int] | None = None,
    ) -> Mutations:
        return filtered_mutations(
            generate,
            filename,
            code,
            covered_lines,
            coverage_excluded_lines,
        )

    file_mutation.create_mutations = create


def main(argv: Sequence[str]) -> None:

    parser = ArgumentParser()
    parser.add_argument("--plugin", type=Path)
    parser.add_argument("--coverage", type=Path)
    parser.add_argument("shell", nargs="*")
    separator = argv.index("--")
    options = parser.parse_args(argv[:separator])
    run = argv[separator + 1 :]
    config().do_not_mutate.extend(options.shell)
    if options.plugin is not None:
        sys.path.insert(0, str(options.plugin.parent))
        config().pytest_add_cli_args.extend(("-p", options.plugin.stem))
    if options.coverage is not None:
        coverage = import_module("mutmut_coverage_runner")
        coverage.install(options.coverage, mutant_names=run[2:])
    install()
    cli(("run", *run))


if __name__ == "__main__":
    main(sys.argv[1:])
