from functools import partial
from pathlib import Path, PurePosixPath
from re import escape
from typing import Final, Never
lazy from collections.abc import Iterable

import std.effect
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.files import Log
from std.record import amend, to
from std.result import Err, Steps, do
from std.schema import Malformed

from checks.base import ast_grep
from checks.base.values import Failed, Passed, Verdict
from checks.languages.checkout import owned, scoped
from checks.languages.judging import checkers_of, undecoded
from checks.languages.rule_files import rule_guide
from checks.languages.tools import NO_UVX, ast_grep_cli
from checks.plan.declaration import Check, Launches, Whole
from checks.plan.skills import Unguided, unguided_line
from checks.plan.units import WHOLE, Units, config_names
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.process import appended, kept
from checks.runtime.runner import log_of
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
        FrozenList.of(
            entry.path.relative_to(taken.prefix)
            for entry in owned(scope, entries=taken.worktree)
            if entry.path.is_relative_to(taken.prefix)
        ),
    )


@std.effect.do
def failing(
    context: Context,
    *,
    config: PurePosixPath,
    rules: Iterable[PurePosixPath],
) -> std.effect.Steps[PurePosixPath | None, Verdict]:
    ids = "|".join(escape(rule.stem) for rule in rules)
    status = yield from appended(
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
        yield from Err(NO_UVX)
    return config if status else None


def unguided_rules(
    context: Context,
    *,
    selected: Iterable[PurePosixPath],
) -> OrderedMapping[PurePosixPath, Unguided]:
    return FrozenOrderedDict.of_pairs(
        (rule, guide)
        for rule in selected
        if (guide := rule_guide(context.project / rule)) is not None
    )


@std.effect.do
def cased(
    context: Context,
    *,
    selected: OrderedSequence[str],
) -> std.effect.Steps[Verdict, Never]:
    match ruled_files(context):
        case Err(error):
            failure = yield from (
                context >> undecoded(check=RULE_CASES, error=error)
            )
            return failure
        case loaded:
            configs = loaded.value.configs
    chosen = FrozenList.of(map(PurePosixPath, selected))
    grouped = FrozenOrderedDict.of_pairs(
        (
            config,
            FrozenList.of(
                rule for rule in chosen if configs.get(rule) == config
            ),
        )
        for config in FrozenOrderedSet.of(configs.get(rule) for rule in chosen)
        if config is not None
    )
    decisions = std.effect.collected(
        (
            failing(context, config=config, rules=rules)
            for config, rules in grouped.items()
        ),
        at_once=1,
    )
    match (yield from decisions.merged()):
        case Verdict() as error:
            return error
        case configs_found:
            pass
    unguided = unguided_rules(context, selected=chosen)
    lines = FrozenList.of(
        unguided_line(path.as_posix(), rule=path.stem, guide=guide)
        for path, guide in unguided.items()
    )
    path: Path = log_of(context, name=RULE_CASES)
    summary = "".join(f"{line}\n" for line in lines).encode()
    yield from kept(Log(path), text=summary)
    failed = FrozenList.of(
        config for config in configs_found if config is not None
    )
    if not failed and not unguided:
        return Verdict(status=Passed())
    return Verdict(
        status=Failed(),
        passed=FrozenOrderedSet.of(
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
            rules = FrozenList.of(map(str, loaded.value.configs))
            if not rules:
                return FrozenList()
    return FrozenList(
        Check(
            name=RULE_CASES,
            run=Whole(run=partial(cased, selected=rules)),
            checkers=checkers_of(cased),
            tools=FrozenList("AST_GREP"),
            launches=Launches.PINNED,
            units=amend(
                WHOLE, to(Units, configs=config_names(*ast_grep.CONFIGS))
            ),
        )
    )
