import libcst as cst
from mutmut.mutation import file_mutation

from standards_python.languages.mutmut_runner import filtered_mutations


def test_generator_keeps_behavioral_changes_and_removes_wording() -> None:
    module, mutations, _, _ = filtered_mutations(
        file_mutation.create_mutations,
        filename="labels.py",
        code='def label(n):\n    return "ready" if n > 3 else "empty"\n',
    )
    changes = {
        (
            module.code_for_node(mutation.original_node),
            module.code_for_node(mutation.mutated_node),
        )
        for mutation in mutations
    }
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
    module, mutations, _, _ = filtered_mutations(
        file_mutation.create_mutations,
        filename="cases.py",
        code=source,
    )
    changed = {
        mutation.contained_by_top_level_function.name.value
        for mutation in mutations
        if mutation.contained_by_top_level_function is not None
        and module.code_for_node(mutation.mutated_node) == "impossible(None)"
    }
    assert changed == {"reachable", "shadowed"}
    assert any(
        mutation.contained_by_top_level_function is not None
        and mutation.contained_by_top_level_function.name.value == "proven"
        and module.code_for_node(mutation.original_node) == "1"
        for mutation in mutations
    )

    removed = {
        mutation.contained_by_top_level_function.name.value
        for mutation in mutations
        if mutation.contained_by_top_level_function is not None
        and isinstance(mutation.mutated_node, cst.Match)
        and "case _" not in module.code_for_node(mutation.mutated_node)
    }
    assert removed == {"reachable", "shadowed"}
