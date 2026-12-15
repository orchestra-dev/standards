from pathlib import PurePosixPath
from typing import Final

from checks.base.values import Finding
from std.collections import FrozenOrderedSet

from standards_python.languages.mutation_fates import source_filtered
from standards_python.rules.mutant_filters import Filtered

PATH: Final = PurePosixPath("mutants/src/app.py")
CALLS: Final = """def g(x: int, name: str) -> str:
    return name * x

def x_f__mutmut_orig(x: int, name: str) -> str:
    return g(x, name)

def x_f__mutmut_1(x: int, name: str) -> str:
    return g(None, name)

def x_f__mutmut_2(x: int, name: str) -> str:
    return g(x + 1, name)
"""
MATCHES: Final = """from typing import assert_never

def x_h__mutmut_orig(x: bool) -> int:
    match x:
        case True:
            return 1
        case False:
            return 2
        case _:
            assert_never(x)

def x_h__mutmut_1(x: bool) -> int:
    match x:
        case True:
            return 1
        case False:
            return 2
        case _:
            assert_never(None)
"""
EQUIVALENT: Final = """class Box:
    def xǁBoxǁhas__mutmut_orig(self, a: int, b: list[int]) -> bool:
        return not (a in b)
    def xǁBoxǁhas__mutmut_1(self, a: int, b: list[int]) -> bool:
        return a not in b
    def xǁBoxǁhas__mutmut_2(self, a: int, b: list[int]) -> bool:
        return not (a in b) or True

def x_k__mutmut_orig() -> int:
    return 1

def x_k__mutmut_1() -> int:
    return True
"""


def finding(line: int, message: str) -> Finding:
    return Finding(
        rule="reportArgumentType",
        message=message,
        path=PATH,
        line=line,
    )


NONE_ARGUMENT: Final = finding(
    8,
    'Argument of type "None" cannot be assigned to parameter "x"',
)


def test_passing_none_where_the_type_forbids_is_killed_by_types() -> None:
    assert source_filtered(CALLS, findings=(NONE_ARGUMENT,)) == Filtered(
        killed=FrozenOrderedSet(("x_f__mutmut_1",)),
        same=FrozenOrderedSet[str](),
    )


def test_assert_never_of_none_is_killed_by_types() -> None:
    rejected = finding(
        19,
        'Argument of type "None" cannot be assigned to parameter "arg"',
    )
    assert source_filtered(
        MATCHES, findings=(rejected,)
    ).killed == FrozenOrderedSet(("x_h__mutmut_1",))


def test_an_error_the_original_also_reports_kills_no_mutant() -> None:
    shared = 'Type of "name" is partially unknown'
    found = source_filtered(
        CALLS,
        findings=(finding(5, shared), finding(8, shared), finding(11, shared)),
    )
    assert found.killed == FrozenOrderedSet[str]()


def test_an_error_naming_its_own_function_matches_the_originals() -> None:
    found = source_filtered(
        CALLS,
        findings=(
            finding(5, '"x_f__mutmut_orig" is unused'),
            finding(8, '"x_f__mutmut_1" is unused'),
        ),
    )
    assert found.killed == FrozenOrderedSet[str]()


def test_a_mutant_the_types_accept_is_kept() -> None:
    assert source_filtered(CALLS, findings=()) == Filtered(
        killed=FrozenOrderedSet[str](),
        same=FrozenOrderedSet[str](),
    )


def test_a_mutant_identical_in_bytecode_is_dropped() -> None:
    assert source_filtered(EQUIVALENT, findings=()).same == FrozenOrderedSet((
        "xǁBoxǁhas__mutmut_1",
    ))
