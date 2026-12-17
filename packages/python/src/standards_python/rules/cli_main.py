from ast import (
    Call,
    Compare,
    Constant,
    Eq,
    If,
    ImportFrom,
    Module,
    Name,
    Raise,
    alias,
    walk,
)
from pathlib import PurePosixPath
from typing import Final
lazy from collections.abc import Iterator

from checks.base.guidance import Guided, Topic
from checks.base.imports import source
from checks.base.items import UNNAMED
from checks.base.modules import module_name, within
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedSet,
)
from std.result import Err, Ok
lazy from checks.base.exceptions import Exceptions
lazy from checks.base.modules import ModuleName
lazy from checks.base.values import Outcome
lazy from std.collections import OrderedMapping

from standards_python.rules import purity
from standards_python.rules.catalog import CLI_MAIN
from standards_python.rules.items import parsed_module
from standards_python.rules.source import Finding, completed
lazy from standards_python.rules.pyproject import Pyproject

MANIFEST: Final = PurePosixPath("pyproject.toml")
MAIN_FILE: Final = "__main__.py"
MAIN_TARGET: Final = ".__main__:main"
GUIDE: Final = Guided(
    note=(
        "import `main` from the shell in `__main__.py` and put only raise SystemExit(main())"
        ' under if __name__ == "__main__"; point each project.scripts entry to its'
        " own <package>.__main__:main"
    ),
    topic=Topic.MODULES,
)


def canonical_guard(node: If) -> bool:
    match node.test:
        case Compare(
            left=Name(id="__name__"),
            ops=[Eq()],
            comparators=[Constant(value="__main__")],
        ):
            return True
        case _:
            return False


def main_guard(node: If) -> bool:
    match node.test:
        case Compare(
            left=Constant(value="__main__"),
            ops=[Eq()],
            comparators=[Name(id="__name__")],
        ):
            return True
        case _:
            return canonical_guard(node)


def exit_main(guard: If) -> bool:
    match guard:
        case If(
            body=[
                Raise(
                    exc=Call(
                        func=Name(id="SystemExit"),
                        args=[Call(func=Name(id="main"), args=[], keywords=[])],
                        keywords=[],
                    ),
                    cause=None,
                ),
            ],
            orelse=[],
        ):
            return True
        case _:
            return False


def main_import(tree: Module) -> str | None:
    match tree.body:
        case [
            ImportFrom(
                module=str() as implementation,
                names=[alias(name="main", asname=None)],
                level=0,
                is_lazy=0,
            ),
            If() as guard,
        ] if canonical_guard(guard) and exit_main(guard):
            return implementation
        case _:
            return None


def refusal(reason: str, *, line: int = 1) -> Finding:
    return Finding(
        line=line,
        column=0,
        code=CLI_MAIN,
        message=f"{reason}; fix: {GUIDE.note}",
        item=UNNAMED,
    )


def wrapper_findings(
    parsed: Module | None,
    *,
    shell: OrderedSet[ModuleName],
) -> Iterator[Finding]:
    implementation = main_import(parsed) if parsed is not None else None
    if implementation is None:
        shape = (
            "__main__.py must contain only an absolute import of main "
            "and the guarded raise SystemExit(main())"
        )
        yield refusal(shape)
    elif module_name(implementation) not in shell:
        missing = (
            "__main__.py must import main from a tracked shell module; "
            f"{implementation!r} is not one"
        )
        yield refusal(missing)


def source_findings(
    path: PurePosixPath,
    *,
    text: str,
    shell: OrderedSet[ModuleName],
) -> Iterator[Finding]:
    parsed = parsed_module(text, filename=path.as_posix())
    if path.name == MAIN_FILE:
        return wrapper_findings(
            parsed.value if not isinstance(parsed, Err) else None,
            shell=shell,
        )
    match parsed:
        case Ok(tree):
            return (
                refusal("A main guard belongs in __main__.py", line=node.lineno)
                for node in walk(tree)
                if isinstance(node, If) and main_guard(node)
            )
        case _:
            return iter(())


def script_target(target: str) -> bool:
    package, ending, extra = target.partition(MAIN_TARGET)
    return (
        bool(ending)
        and not extra
        and all(name.isidentifier() for name in package.split("."))
    )


def manifest_findings(
    declared: Pyproject,
    *,
    sources: OrderedMapping[PurePosixPath, str],
) -> Iterator[Finding]:
    available = FrozenOrderedSet(
        f"{source(path).module}:main"
        for path in sources
        if path.name == MAIN_FILE
    )
    targets = FrozenList(declared.scripts.values())
    for script, target in declared.scripts.items():
        prefix = f"project.scripts.{script} = {target!r}"
        if not script_target(target):
            yield refusal(f"{prefix} must target <package>.__main__:main")
        elif target not in available:
            yield refusal(f"{prefix} has no tracked __main__.py")
        elif targets.count(target) > 1:
            yield refusal(
                f"{prefix} must not share a package with another script"
            )


def run(
    declared: Pyproject,
    *,
    sources: OrderedMapping[PurePosixPath, str],
    exceptions: Exceptions,
) -> Outcome:
    core = purity.trusted_modules(declared)
    shell = FrozenOrderedSet(
        module
        for path in sources
        if path.name != MAIN_FILE
        and not within(module := source(path).module, roots=core)
    )
    found = FrozenOrderedDict((
        (MANIFEST, FrozenList(manifest_findings(declared, sources=sources))),
        *(
            (path, FrozenList(source_findings(path, text=text, shell=shell)))
            for path, text in sources.items()
        ),
    ))
    return completed(CLI_MAIN, found=found, exceptions=exceptions)
