from functools import partial
lazy from collections.abc import Iterable

from std.collections import FrozenList

from checks.base.exceptions import RULES
from checks.languages import documentation, tracked_files
from checks.languages.automation import workflow
from checks.languages.judging import checkers_of
from checks.languages.rule_cases import rule_cases
from checks.languages.scanning import rule_inputs, rules_units, validate_scans
from checks.languages.skills import skills_check
from checks.plan.declaration import Check, RuleUse, Whole
from checks.runtime.package import languages
lazy from checks.languages.scanning import RuleInputs
lazy from checks.plan.declaration import Context, Step, WholeStep


def repository_checks(
    context: Context,
    *,
    policy: WholeStep,
    scan: Step,
    inputs: RuleInputs | None = None,
    shipped: Iterable[str] = (),
) -> FrozenList[Check]:
    shipped_paths = FrozenList(shipped)
    return FrozenList((
        Check(
            name="exceptions",
            run=Whole(run=policy),
            checkers=checkers_of(policy),
            rule_use=RuleUse.DEFINITIONS,
            shipped=shipped_paths,
        ),
        Check(
            name=RULES,
            run=scan,
            validate=partial(validate_scans, scans=inputs.scans)
            if inputs is not None
            else None,
            checkers=checkers_of(scan),
            rule_use=RuleUse.SCAN,
            shipped=FrozenList(rule_inputs(context, shipped=shipped_paths)),
            units=rules_units(
                context,
                shipped=shipped_paths,
                config=inputs.config if inputs is not None else (),
            ),
            tools=FrozenList(("AST_GREP",)),
        ),
        workflow(context),
        *rule_cases(context),
        *documentation.checks(context),
        *tracked_files.checks(context),
        skills_check(context, loaders=languages()),
    ))
