from collections.abc import Iterable

import libcst
from mutmut.mutation import file_mutation
from mutmut.mutation.file_mutation import Mutation
from std.collections import FrozenOrderedSet

from standards_python.languages.mutmut_runner import retained_mutations


def test_generator_keeps_behavioral_changes_and_removes_wording() -> None:
    module, generated, _, _ = file_mutation.create_mutations(
        filename="labels.py",
        code='def label(n):\n    return "ready" if n > 3 else "empty"\n',
    )
    changes = FrozenOrderedSet(
        (
            module.code_for_node(mutation.original_node),
            module.code_for_node(mutation.mutated_node),
        )
        for mutation in retained_mutations(module, generated)
    )
    assert (" > 3", " >= 3") in changes
    assert ("3", "4") in changes
    assert all(before not in {'"ready"', '"empty"'} for before, _ in changes)


def test_generator_keeps_reachable_or_shadowed_assert_never() -> None:
    source = """from typing import assert_never as impossible

def proven(x):
    match x is None:
        case True:
            return 1
        case False:
            return 2
        case _:
            impossible(x)

def reachable(x):
    match x:
        case True:
            return 1
        case False:
            return 2
        case _:
            impossible(x)

def shadowed(x, impossible):
    match x is None:
        case True:
            return 1
        case False:
            return 2
        case _:
            impossible(x)
"""
    module, generated, _, _ = file_mutation.create_mutations(
        filename="cases.py",
        code=source,
    )
    mutations = (*retained_mutations(module, generated),)
    changed = FrozenOrderedSet(
        mutation.contained_by_top_level_function.name.value
        for mutation in mutations
        if mutation.contained_by_top_level_function is not None
        and module.code_for_node(mutation.mutated_node) == "impossible(None)"
    )
    assert changed == FrozenOrderedSet(("reachable", "shadowed"))
    assert any(
        mutation.contained_by_top_level_function is not None
        and mutation.contained_by_top_level_function.name.value == "proven"
        and module.code_for_node(mutation.original_node) == "1"
        for mutation in mutations
    )

    assert removed_catchalls(module, mutations) == FrozenOrderedSet((
        "reachable",
        "shadowed",
    ))


def removed_catchalls(
    module: libcst.Module,
    mutations: Iterable[Mutation],
) -> FrozenOrderedSet[str]:
    return FrozenOrderedSet(
        mutation.contained_by_top_level_function.name.value
        for mutation in mutations
        if mutation.contained_by_top_level_function is not None
        and removed_wildcard(module, mutation)
    )


def removed_wildcard(module: libcst.Module, mutation: Mutation) -> bool:
    return isinstance(
        mutation.mutated_node, libcst.Match
    ) and "case _" not in module.code_for_node(mutation.mutated_node)
