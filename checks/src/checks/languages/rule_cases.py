from dataclasses import replace
from functools import partial
from pathlib import Path, PurePosixPath
from re import escape
from typing import Final
lazy from collections.abc import Iterable

from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.result import Err, Ok, Result, Steps, collected, do
from std.schema import Malformed

from checks.base import ast_grep
from checks.base.values import Failed, Passed, Verdict
from checks.languages.checkout import owned, scoped
from checks.languages.judging import checkers_of, undecoded
from checks.languages.rule_files import rule_guide
from checks.languages.tools import NO_UVX, ast_grep_cli
from checks.plan.declaration import Check, Whole
from checks.plan.skills import Unguided, unguided_line
from checks.plan.units import WHOLE, config_names
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.process import appended
from checks.runtime.runner import defer, log_of
lazy from checks.plan.declaration import Context

RULE_CASES: Final = "rule-cases"


@do
def ruled_files(context: Context) -> Steps[ast_grep.Rules, Malformed]:
    match context.snapshot:
        case Err():
            return ast_grep.rules(())
        case returned:
            taken = returned.value
    scope = yield from scoped(context, taken=taken)
    return ast_grep.rules(
        FrozenList(
            entry.path.relative_to(taken.prefix)
            for entry in owned(scope, entries=taken.worktree)
            if entry.path.is_relative_to(taken.prefix)
        ),
    )


def failing(
    context: Context,
    *,
    config: PurePosixPath,
    rules: Iterable[PurePosixPath],
) -> Result[PurePosixPath | None, Verdict]:
    ids = "|".join(escape(rule.stem) for rule in rules)
    status = appended(
        context,
        argv=(
            *ast_grep_cli(context),
            "test",
            "--config",
            config.as_posix(),
            "--skip-snapshot-tests",
            "--filter",
            f"^(?:{ids})$",
        ),
        log=log_of(context, name=RULE_CASES),
        cwd=context.project.as_posix(),
    )
    if status == NOT_STARTED:
        return Err(NO_UVX)
    return Ok(config if status else None)


def unguided_rules(
    context: Context,
    *,
    selected: Iterable[PurePosixPath],
) -> OrderedMapping[PurePosixPath, Unguided]:
    return FrozenOrderedDict(
        (rule, guide)
        for rule in selected
        if (guide := rule_guide(context.project / rule)) is not None
    )


def cased(context: Context, *, selected: OrderedSequence[str]) -> Verdict:
    match ruled_files(context):
        case Err(error):
            return undecoded(context, check=RULE_CASES, error=error)
        case loaded:
            configs = loaded.value.configs
    chosen = FrozenList(map(PurePosixPath, selected))
    grouped = FrozenOrderedDict(
        (
            config,
            FrozenList(rule for rule in chosen if configs.get(rule) == config),
        )
        for config in FrozenOrderedSet(configs.get(rule) for rule in chosen)
        if config is not None
    )
    match collected(
        failing(context, config=config, rules=rules)
        for config, rules in grouped.items()
    ):
        case Err(error):
            return error
        case returned:
            configs_found = returned.value
    unguided = unguided_rules(context, selected=chosen)
    lines = FrozenList(
        unguided_line(path.as_posix(), rule=path.stem, guide=guide)
        for path, guide in unguided.items()
    )
    path: Path = log_of(context, name=RULE_CASES)
    with path.open("ab") as log:
        _ = log.write("".join(f"{line}\n" for line in lines).encode())
    failed = FrozenList(
        config for config in configs_found if config is not None
    )
    if not failed and not unguided:
        return Verdict(status=Passed())
    return Verdict(
        status=Failed(),
        passed=FrozenOrderedSet(
            rule.as_posix()
            for config, rules in grouped.items()
            if config not in failed
            for rule in rules
            if rule not in unguided
        ),
    )


def rule_cases(context: Context) -> FrozenList[Check]:
    match ruled_files(context):
        case Err():
            rules = FrozenList()
        case loaded:
            rules = FrozenList(map(str, loaded.value.configs))
            if not rules:
                return FrozenList()
    return FrozenList((
        Check(
            name=RULE_CASES,
            run=Whole(run=partial(defer(cased), selected=rules)),
            checkers=checkers_of(cased),
            tools=FrozenList(("AST_GREP",)),
            units=replace(WHOLE, configs=config_names(*ast_grep.CONFIGS)),
        ),
    ))
