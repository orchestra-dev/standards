from dataclasses import replace
from functools import partial
from itertools import starmap
from pathlib import Path, PurePosixPath
from typing import Final, Literal, Never, final
lazy from collections.abc import Iterator

from librarian.core.digests import (
    Digest,
    chunks_digest,
    content_digest,
    source_chunks,
)
from librarian.core.process_inputs import FileCalls
from librarian.shell.process_inputs import InputTree
from librarian.shell.python_clean import ParserEnvironment, parser_environment
from std import blocking
from std.codec import Json
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Steps, collected, do
from std.record import record, stateful
from std.result import Ok, catching
lazy from std.collections import OrderedMapping, OrderedSequence, OrderedSet

from checks.base import ast_grep
from checks.base.ast_grep import RuleGrammar
from checks.languages.scan_process import rule_inputs
from checks.languages.syntax_report import Language, Request, Source
from checks.runtime.isolation import sources
from checks.runtime.wasm_assets import Runtime, syntax_runtime
lazy from checks.languages.scan_process import RuleScan
lazy from checks.plan.declaration import Context

type Contents = OrderedMapping[PurePosixPath, bytes]
HOME: Final = Path(__file__).parent
ADAPTERS: Final = FrozenList((
    HOME / "judging.py",
    HOME / "scan_process.py",
    HOME / "scanning.py",
    HOME / "syntax.py",
    HOME / "syntax_inputs.py",
    HOME / "syntax_report.py",
    HOME.parent / "base" / "ast_grep.py",
    HOME.parent / "runtime" / "decoder.py",
    HOME.parent / "runtime" / "payloads.py",
))


def language(path: PurePosixPath, *, grammar: RuleGrammar) -> Language | None:
    match grammar, path.suffix:
        case "python", ".py" | ".pyi" | ".pyw" | ".py3":
            return "Python"
        case "rust", ".rs":
            return "Rust"
        case "typescript", ".ts" | ".mts" | ".cts":
            return "TypeScript"
        case "typescript" | "tsx", ".tsx":
            return "Tsx"
        case "typescript", ".js" | ".jsx" | ".mjs" | ".cjs":
            return "JavaScript"
        case _:
            return None


@final
@record
class Policy:
    grammar: RuleGrammar
    selection: Literal["rules", "items"]
    rules: FrozenOrderedDict[str, str]
    utilities: FrozenList[str]


@final
@record
class Selection:
    policy: bytes
    rules: FrozenOrderedSet[str]


@final
@stateful
class Batch:
    policy: Policy
    requests: FrozenOrderedDict[PurePosixPath, Request]
    calls: FileCalls

    def select(self, rules: OrderedSet[str]) -> Selection | None:
        if not rules or any(
            name not in self.calls.operations for name in rules
        ):
            return None
        chosen = FrozenOrderedDict(
            (name, data)
            for name, data in self.policy.rules.items()
            if name in rules or name not in self.calls.operations
        )
        policy = replace(self.policy, rules=chosen)
        match Json(Policy, preserve_type=False).render(policy):
            case Ok(text):
                return Selection(
                    policy=text.encode(), rules=FrozenOrderedSet(rules)
                )
            case _:
                return None


@final
@stateful
class Plan:
    runtime: Runtime
    batches: FrozenOrderedDict[str, Batch]

    def inputs(self) -> OrderedSequence[FileCalls]:
        return FrozenList(batch.calls for batch in self.batches.values())


def shared_chunks(
    runtime: Digest,
    *,
    resources: Contents,
    policy: Policy,
    selected: OrderedSet[str],
) -> Iterator[bytes]:
    yield from source_chunks("runtime", data=runtime.encode())
    yield from source_chunks("grammar", data=policy.grammar.encode())
    yield from source_chunks("selection", data=policy.selection.encode())
    for path, data in resources.items():
        if path.parent.name == "rules" and path.stem in selected:
            continue
        yield from source_chunks(path.as_posix(), data=data)


def request(
    path: PurePosixPath,
    *,
    grammar: RuleGrammar,
    data: bytes,
) -> Request | None:
    expected = language(path, grammar=grammar)
    if expected is None:
        return None
    source = Source(path=path.as_posix(), text=data.decode())
    match Json(Source, preserve_type=False).render(source):
        case Ok(text):
            return Request(language=expected, argument=text.encode())
        case _:
            return None


def policy_of(
    scan: RuleScan,
    *,
    grammar: RuleGrammar,
    resources: Contents,
) -> Policy | None:
    for path in resources:
        match path.parts:
            case (name,) if name == scan.config.name:
                pass
            case ("rules" | "utils", _) if path.suffix == ".yml":
                pass
            case _:
                return None
    rules = FrozenOrderedDict(
        (path.stem, data.decode())
        for path, data in resources.items()
        if path.parent.name == "rules"
    )
    if FrozenOrderedSet(rules) != scan.shipped:
        return None
    utilities = FrozenList(
        data.decode()
        for path, data in resources.items()
        if path.parent.name == "utils"
    )
    return Policy(
        grammar=grammar,
        selection="items" if scan.selected == ast_grep.ONLY_ITEMS else "rules",
        rules=rules,
        utilities=utilities,
    )


@catching(UnicodeError)
def captured(
    scan: RuleScan,
    *,
    runtime: Digest,
    resources: InputTree,
    project: InputTree,
) -> Batch | None:
    match scan.shipped, scan.grammar:
        case (None, _) | (_, None):
            return None
        case _:
            pass
    expected = ast_grep.Inventory(
        files=scan.files,
        empty=FrozenOrderedSet(),
        shipped=scan.shipped,
        selected=scan.selected,
    )
    rules = expected.requested()
    if not rules:
        return None
    match resources.contents(), project.contents():
        case Ok(documents), Ok(files) if (
            documents is not None and files is not None
        ):
            pass
        case _:
            return None
    policy = policy_of(scan, grammar=scan.grammar, resources=documents)
    if policy is None:
        return None
    requests = FrozenOrderedDict(
        (path, invocation)
        for path in scan.files
        if (data := files.get(path)) is not None
        and (invocation := request(path, grammar=scan.grammar, data=data))
        is not None
    )
    operations = FrozenOrderedDict(
        (path.stem, content_digest(data))
        for path, data in documents.items()
        if path.parent.name == "rules" and path.stem in rules
    )
    if (
        len(requests) != len(scan.files)
        or FrozenOrderedSet(operations) != rules
    ):
        return None
    shared = chunks_digest(
        shared_chunks(
            runtime, resources=documents, policy=policy, selected=rules
        )
    )
    arguments = FrozenOrderedDict(
        (path, content_digest(invocation.argument))
        for path, invocation in requests.items()
    )
    return Batch(
        policy=policy,
        requests=requests,
        calls=FileCalls(
            context=shared, operations=operations, arguments=arguments
        ),
    )


@do
def batch(
    context: Context,
    *,
    scan: RuleScan,
    runtime: Digest,
) -> Steps[Batch | None, Never]:
    inputs = sources(context, files=scan.files)
    match scan.shipped, scan.grammar:
        case (None, _) | (_, None):
            return None
        case _:
            pass
    if not inputs:
        return None
    rules = rule_inputs(
        scan.config, expected=scan.shipped, grammar=scan.grammar
    )
    match (yield from rules.merged()):
        case InputTree() as tree:
            pass
        case _:
            return None
    project = InputTree(root=context.project, files=inputs)
    capture = partial(
        captured, scan, runtime=runtime, resources=tree, project=project
    )
    match (yield from blocking.call(capture).merged()):
        case Batch() as planned:
            return planned
        case _:
            return None


def python_chunks(
    runtime: Digest,
    *,
    parser: ParserEnvironment,
) -> Iterator[bytes]:
    yield from source_chunks("runtime", data=runtime.encode())
    yield from source_chunks("python-parser", data=parser.settings.encode())
    for path in (HOME.parent / "base" / "imports.py", *parser.files):
        yield from source_chunks(str(path), data=path.read_bytes())


@catching(OSError)
def python_runtime(runtime: Digest) -> Digest | None:
    match parser_environment():
        case Ok(ParserEnvironment() as parser):
            return chunks_digest(python_chunks(runtime, parser=parser))
        case _:
            return None


@do
def python_identity(
    runtime: Digest,
    *,
    planned: OrderedMapping[str, RuleScan],
) -> Steps[Digest | None, Never]:
    if not any(scan.grammar == "python" for scan in planned.values()):
        return runtime
    digest = partial(python_runtime, runtime)
    match (yield from blocking.call(digest).merged()):
        case OSError():
            return None
        case identity:
            return identity


@do
def plan(
    context: Context,
    *,
    planned: OrderedMapping[str, RuleScan],
) -> Steps[Plan | None, Never]:
    if context.local is None or not planned:
        return None
    if not all(
        scan.grammar is not None and scan.shipped is not None
        for scan in planned.values()
    ):
        return None
    load = syntax_runtime(context.pins.AST_GREP, adapters=ADAPTERS)
    match (yield from load.merged()):
        case Runtime() as runtime:
            pass
        case _:
            return None
    python = yield from python_identity(runtime.identity, planned=planned)
    if python is None:
        return None

    @do
    def named(
        name: str,
        scan: RuleScan,
    ) -> Steps[tuple[str, Batch | None], Never]:
        program = python if scan.grammar == "python" else runtime.identity
        part = yield from batch(context, scan=scan, runtime=program)
        return name, part

    declarations = starmap(named, planned.items())
    parts = yield from collected(declarations, at_once=1)
    batches = FrozenOrderedDict(
        (name, part) for name, part in parts if part is not None
    )
    if len(batches) != len(planned):
        return None
    return Plan(runtime=runtime, batches=batches)
