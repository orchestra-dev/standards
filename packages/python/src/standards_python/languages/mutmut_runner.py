import sys
from collections.abc import Callable, Iterable, Iterator
from importlib.metadata import version
from json import dumps
from os import environ, getpid
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Final, NamedTuple, Protocol, TypedDict, cast

import libcst
import libcst.matchers
from libcst.metadata import (
    CodeRange,
    GlobalScope,
    MetadataWrapper,
    PositionProvider,
    QualifiedName,
    QualifiedNameSource,
    Scope,
    ScopeProvider,
)
from mutmut import __main__
from mutmut.__main__ import cli, create_mutants, store_lines_covered_by_tests
from mutmut.configuration import config, get_mutants_dir
from mutmut.mutation import file_mutation
from mutmut.mutation.data import SourceFileMutationData
from mutmut.mutation.file_mutation import (
    MODULE_STATEMENT,
    MutatedFile,
    Mutation,
)
from mutmut.mutation.trampoline import set_mutant_under_test
from mutmut.utils.file_utils import (
    copy_also_copy_files,
    copy_src_dir,
    setup_source_paths,
    walk_mutatable_files,
)
from mutmut.utils.format_utils import get_mutant_name

if TYPE_CHECKING:
    from standards_python.languages import mutmut_coverage_runner
else:
    lazy import mutmut_coverage_runner


class Generated(NamedTuple):
    module: libcst.Module
    mutations: list[Mutation]
    ignored_classes: set[str]
    ignored_functions: set[str]


ASSERT_NEVER: Final = (
    QualifiedName("typing.assert_never", QualifiedNameSource.IMPORT),
    QualifiedName("typing_extensions.assert_never", QualifiedNameSource.IMPORT),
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
    match arm:
        case libcst.MatchCase(
            pattern=libcst.MatchAs(pattern=None, name=None),
            body=libcst.IndentedBlock(
                body=[
                    libcst.SimpleStatementLine(
                        body=[libcst.Expr(value=libcst.Call() as call)],
                    )
                ],
            ),
        ):
            return call
        case _:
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


def boolean_cases(arms: Iterable[libcst.MatchCase]) -> Iterator[str]:
    return (
        arm.pattern.value.value
        for arm in arms
        if isinstance(arm.pattern, libcst.MatchSingleton) and arm.guard is None
    )


def exhaustive_booleans(prior: Iterable[libcst.MatchCase]) -> bool:
    cases = (*boolean_cases(prior),)
    return "True" in cases and "False" in cases


def unreachable_arms(match_node: libcst.Match) -> Iterator[libcst.MatchCase]:
    boolean = boolean_subject(match_node.subject)
    return (
        arm
        for index, arm in enumerate(match_node.cases)
        if (isinstance(arm.guard, libcst.Name) and arm.guard.value == "False")
        or (
            boolean
            and arm.guard is None
            and exhaustive_booleans(match_node.cases[:index])
        )
    )


def canonical(call: libcst.Call, scope: Scope) -> bool:
    bindings = binding_names(call)
    resolved = scope.get_qualified_names_for(call.func)
    return (
        bindings is not None
        and len(resolved) == 1
        and all(name in ASSERT_NEVER for name in resolved)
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
        proposed := (
            *(
                (arm, call)
                for match_node in libcst.matchers.findall(
                    module, libcst.matchers.Match()
                )
                if isinstance(match_node, libcst.Match)
                for arm in unreachable_arms(match_node)
                if (call := assertion_in(arm))
            ),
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
    arms: Iterable[libcst.MatchCase],
) -> bool:
    match before, after:
        case libcst.Match(cases=original), libcst.Match(cases=remaining) if (
            len(original) == len(remaining) + 1
        ):
            return any(
                arm in arms
                and (*remaining,) == (*original[:index], *original[index + 1 :])
                for index, arm in enumerate(original)
            )
        case _:
            return False


def retained_mutations(
    module: libcst.Module,
    mutations: Iterable[Mutation],
) -> Iterator[Mutation]:
    assertions = (*dead_assertions(module),)
    arms = (*(arm for arm, _ in assertions),)
    calls = (*(call for _, call in assertions),)
    messages = (*assertion_messages(module),)

    def included(mutation: Mutation) -> bool:
        before = mutation.original_node
        after = mutation.mutated_node
        return (
            before not in calls
            and not removed_assertion(before, after, arms=arms)
            and not wording_only(before, after, messages=messages)
        )

    return filter(included, mutations)


def assertion_messages(module: libcst.Module) -> Iterator[libcst.SimpleString]:
    return (
        found.msg
        for found in libcst.matchers.findall(module, libcst.matchers.Assert())
        if isinstance(found, libcst.Assert)
        and isinstance(found.msg, libcst.SimpleString)
    )


def wording_only(
    before: libcst.CSTNode,
    after: libcst.CSTNode,
    *,
    messages: Iterable[libcst.SimpleString],
) -> bool:
    return (
        isinstance(before, libcst.SimpleString)
        and before in messages
        and isinstance(after, libcst.SimpleString)
        and isinstance(before.evaluated_value, str)
        and isinstance(after.evaluated_value, str)
    )


def save_metadata(
    data: SourceFileMutationData,
    save: Callable[[SourceFileMutationData], None],
) -> None:
    path = data.meta_path
    temporary = path.with_suffix(f".meta.{getpid()}.tmp")
    data.meta_path = temporary
    try:
        save(data)
        _ = temporary.replace(path)
    finally:
        data.meta_path = path
        temporary.unlink(missing_ok=True)


class Change(TypedDict, closed=True):
    before: str
    after: str
    line: int
    column: int


class Positions(Protocol):
    def get(self, key: libcst.CSTNode, /) -> CodeRange | None: ...


def recorded_change(
    module: libcst.Module,
    mutation: Mutation,
    *,
    positions: Positions,
) -> Change | None:
    if position := positions.get(mutation.original_node):
        return Change(
            before=module.code_for_node(mutation.original_node),
            after=module.code_for_node(mutation.mutated_node),
            line=position.start.line,
            column=position.start.column,
        )
    return None


def write_changes(path: Path, *, document: str) -> None:
    report = get_mutants_dir() / f"{path}.changes"
    temporary = report.with_suffix(f".changes.{getpid()}.tmp")
    _ = temporary.write_text(document, encoding="utf-8")
    _ = temporary.replace(report)


type Arrangement = tuple[
    Iterable[MODULE_STATEMENT],
    Iterable[MODULE_STATEMENT],
    Iterable[MODULE_STATEMENT],
    Iterable[str],
]
type Arrange[T: Arrangement] = Callable[
    [libcst.FunctionDef, Iterable[Mutation], str | None], T
]


def recording_arrangement[T: Arrangement](
    original: Arrange[T],
    *,
    source: Path,
    module: libcst.Module,
    record: Callable[[Iterable[tuple[str, Change]]], None],
) -> Arrange[T]:
    positions = MetadataWrapper(module, unsafe_skip_copy=True).resolve(
        PositionProvider
    )

    def arranged(
        function: libcst.FunctionDef,
        mutants: Iterable[Mutation],
        class_name: str | None,
    ) -> T:
        group = (*mutants,)
        arrangement = original(function, group, class_name)
        _, _, _, names = arrangement
        record(
            (get_mutant_name(source, name), change)
            for name, item in zip(names, group, strict=True)
            if (change := recorded_change(module, item, positions=positions))
        )
        return arrangement

    return arranged


def captured_combination(
    source: Path,
    module: libcst.Module,
    *,
    combine: Callable[[], MutatedFile],
) -> MutatedFile:
    original = file_mutation.function_trampoline_arrangement
    records = dict[str, Change]()
    file_mutation.function_trampoline_arrangement = recording_arrangement(
        original, source=source, module=module, record=records.update
    )
    try:
        output = combine()
    finally:
        file_mutation.function_trampoline_arrangement = original
    write_changes(source, document=dumps(records))
    return output


class NativeCommand(Protocol):
    mutate_file_contents: object


def install_cli_mutation(command: object, *, mutation: object) -> None:
    native: NativeCommand = cast("NativeCommand", command)
    native.mutate_file_contents = mutation


def install_changes() -> None:
    native = file_mutation.mutate_file_contents
    combine = file_mutation.combine_mutations_to_source

    def mutated(
        filename: str,
        code: str,
        covered_lines: set[int] | None = None,
        coverage_excluded_lines: set[int] | None = None,
    ) -> MutatedFile:
        def combined(
            module: libcst.Module,
            mutations: Iterable[Mutation],
            ignored_classes: set[str] | None = None,
            ignored_functions: set[str] | None = None,
        ) -> MutatedFile:
            def combine_source() -> MutatedFile:
                return combine(
                    module, (*mutations,), ignored_classes, ignored_functions
                )

            return captured_combination(
                Path(filename), module, combine=combine_source
            )

        file_mutation.combine_mutations_to_source = combined
        try:
            return native(
                filename,
                code,
                covered_lines,
                coverage_excluded_lines,
            )
        finally:
            file_mutation.combine_mutations_to_source = combine

    file_mutation.mutate_file_contents = mutated
    install_cli_mutation(__main__, mutation=mutated)


def install() -> None:
    save = SourceFileMutationData.save
    generate = file_mutation.create_mutations

    def atomic_save(self: SourceFileMutationData) -> None:
        save_metadata(self, save)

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

    SourceFileMutationData.save = atomic_save
    file_mutation.create_mutations = create
    install_changes()


class Option(NamedTuple):
    path: Path | None
    remaining: Iterable[str]


def option(args: Iterable[str], flag: str) -> Option:
    match arguments := (*args,):
        case [option_name, path, *remaining] if option_name == flag:
            return Option(path=Path(path), remaining=remaining)
        case _:
            return Option(path=None, remaining=arguments)


def reset_native_codes(names: Iterable[str]) -> None:
    selected = (*names,)
    for path in walk_mutatable_files():
        reset_source_codes(path, names=selected)


def reset_source_codes(path: Path, *, names: Iterable[str]) -> None:
    data = SourceFileMutationData(path=path)
    data.load()
    if not (
        selected := (
            *(
                key
                for key, code in data.exit_code_by_key.items()
                if code is not None and key in names
            ),
        )
    ):
        return
    data.exit_code_by_key.update((key, None) for key in selected)
    for key in selected:
        _ = data.durations_by_key.pop(key, None)
    data.save()


def configure_mutmut(excluded: Iterable[str]) -> None:
    settings = config()
    if workspace := environ.get("CHECKS_MUTMUT_WORKSPACE"):
        folder = Path(workspace)
        settings.mutants_dir = folder
        settings.resolved_mutated_source_paths[:] = map(
            folder.joinpath, settings.source_paths
        )
        settings.log_file_path = str(folder / "mutmut-debug.log")
        settings.use_git_change_detection = False
        settings.pytest_add_cli_args.extend(("-p", "no:cacheprovider"))
    settings.do_not_mutate.extend(excluded)
    sys.path.insert(0, str(Path(__file__).parent / "hypothesis_plugin"))
    config().pytest_add_cli_args.extend((
        "-p",
        "standards_hypothesis_runner",
        "--standards-hypothesis-profile=mutation",
    ))
    install()


def prepare_mutants(jobs: int) -> None:
    copy_src_dir()
    copy_also_copy_files()
    setup_source_paths()
    store_lines_covered_by_tests()
    _ = create_mutants(jobs)


def generated(*, jobs: int, excluded: Iterable[str], marker: Path) -> None:
    if marker.is_file():
        return
    configure_mutmut(excluded)
    set_mutant_under_test("mutant_generation")
    marker.parent.mkdir(exist_ok=True)
    prepare_mutants(jobs)
    saved(marker, contents=version("mutmut"))


def saved(path: Path, *, contents: str) -> None:
    with NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        encoding="utf-8",
        delete=False,
    ) as temporary:
        _ = temporary.write(contents)
    _ = Path(temporary.name).replace(path)


def main(argv: Iterable[str]) -> None:
    arguments = (*argv,)
    separator = arguments.index("--")
    plugin = option(arguments[:separator], "--plugin")
    coverage = option(plugin.remaining, "--coverage")
    run = arguments[separator + 1 :]
    configure_mutmut(coverage.remaining)
    if plugin.path is not None:
        sys.path.insert(0, str(plugin.path.parent))
        config().pytest_add_cli_args.extend(("-p", plugin.path.stem))
        reset_native_codes(run[2:])
    if coverage.path is not None:
        mutmut_coverage_runner.install(coverage.path, mutant_names=run[2:])
    cli(("run", *run))


if __name__ == "__main__":
    main(sys.argv[1:])
