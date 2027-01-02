lazy from collections.abc import Iterable

from std.collections import FrozenList

from checks.base.exceptions import RULES
from checks.languages import documentation, tracked_files
from checks.languages.automation import workflow
from checks.languages.judging import checkers_of
from checks.languages.rule_cases import rule_cases
from checks.languages.scanning import rule_inputs, rules_units
from checks.languages.skills import skills_check
from checks.plan.declaration import Check, Launches, Whole
from checks.runtime.package import languages
lazy from checks.plan.declaration import Context, Step, WholeStep
lazy from checks.plan.units import Config


def repository_checks(
    context: Context,
    *,
    policy: WholeStep,
    scan: Step,
    rule_config: Iterable[Config] = (),
    shipped: Iterable[str] = (),
) -> FrozenList[Check]:
    shipped_paths = FrozenList.of(shipped)
    return FrozenList(
        Check(
            name="exceptions",
            run=Whole(run=policy),
            checkers=checkers_of(policy),
            shipped=shipped_paths,
            launches=Launches.NONE,
        ),
        Check(
            name=RULES,
            run=scan,
            checkers=checkers_of(scan),
            shipped=FrozenList.of(rule_inputs(context, shipped=shipped_paths)),
            units=rules_units(
                context, shipped=shipped_paths, config=rule_config
            ),
            tools=FrozenList("AST_GREP"),
            launches=Launches.PINNED,
        ),
        workflow(context),
        *rule_cases(context),
        *documentation.checks(context),
        *tracked_files.checks(context),
        skills_check(context, loaders=languages()),
    )
