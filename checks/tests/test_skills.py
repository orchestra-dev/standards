from pathlib import PurePosixPath
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import amend, to

from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Reach, Topic
from checks.base.modules import module_name
from checks.base.values import Finding
from checks.plan.skills import (
    CoreSettings,
    Guidance,
    Linter,
    Missing,
    Profile,
    RuleSource,
    Snippet,
    Unguided,
    drifted,
    rendered,
    skills,
    unguided,
)

FAILING: Final = Snippet(code="items = []\n")
PASSING: Final = Snippet(code="items = ()\n")
NAMED: Final = RuleSource(
    rule=RuleId("name-it"),
    language="python",
    origin="rules/name-it.yml",
    guide=Guided(note="name what it holds", topic=Topic.NAMING),
)
FROZEN: Final = RuleSource(
    rule=RuleId("freeze-it"),
    language="python",
    origin="rules/freeze-it.yml",
    guide=Guided(note="use a tuple", topic=Topic.IMMUTABILITY),
    failing=FAILING,
    passing=PASSING,
)
PURE_CORE: Final = RuleSource(
    rule=RuleId("PUR001"),
    language="python",
    origin="the python checks",
    guide=Guided(
        note="import only core modules",
        topic=Topic.IMPORTS,
        reach=Reach.CORE,
    ),
)
SETTINGS: Final = CoreSettings(
    part=PurePosixPath("app"),
    source=PurePosixPath("app/pyproject.toml"),
    modules=FrozenOrderedSet.of(map(module_name, ("app.core", "app.model"))),
    pure=FrozenList(module_name("yaml")),
)
BARE: Final = RuleSource(
    rule=RuleId("bare"),
    language="python",
    origin="rules/bare.yml",
    guide=Unguided(missing=FrozenOrderedSet(Missing.TOPIC)),
)
SKILL_MD: Final = PurePosixPath(".agents/skills/standards-python/SKILL.md")
EXAMPLES_MD: Final = PurePosixPath(
    ".agents/skills/standards-python/examples.md",
)
HEAD: Final = (
    "---\nname: standards-python\ndescription: The standards' rules for"
    " Python code."
)
FROZEN_EXAMPLE: Final = (
    "## `freeze-it`\n\nFails:\n\n```python\nitems = []\n```\n\n"
    "Passes:\n\n```python\nitems = ()\n```\n"
)


def test_a_skill_lists_each_guided_rule_once_under_its_topic_in_topic_order() -> (
    None
):
    [skill] = skills(
        (NAMED, FROZEN, BARE, NAMED),
        profiles=FrozenOrderedDict[str, FrozenList[Profile]](),
        settings=FrozenOrderedDict[str, FrozenList[CoreSettings]](),
    )
    assert skill.name == "standards-python"
    assert FrozenList.of(skill.guidance) == (Topic.NAMING, Topic.IMMUTABILITY)
    assert skill.guidance.get(Topic.IMMUTABILITY) == (
        Guidance(
            rule=RuleId("freeze-it"),
            topic=Topic.IMMUTABILITY,
            instruction="use a tuple",
            failing=FAILING,
            passing=PASSING,
        ),
    )
    assert len(skill.guidance.get(Topic.NAMING, ())) == 1


def test_a_language_with_only_a_profile_still_gets_a_skill() -> None:
    profile = Profile(tool=Linter.CLIPPY, summary=FrozenList("deny all"))
    [skill] = skills(
        (),
        profiles=FrozenOrderedDict.of({"rust": (profile,)}),
        settings=FrozenOrderedDict[str, FrozenList[CoreSettings]](),
    )
    assert skill.name == "standards-rust"
    assert skill.profiles == (profile,)
    rust = PurePosixPath(".agents/skills/standards-rust/SKILL.md")
    text = rendered(skill).get(rust, "")
    assert "## The clippy profile\n\n- deny all\n" in text


def test_the_skill_file_holds_each_note_and_the_examples_its_snippets() -> None:
    [skill] = skills(
        (NAMED, FROZEN),
        profiles=FrozenOrderedDict[str, FrozenList[Profile]](),
        settings=FrozenOrderedDict[str, FrozenList[CoreSettings]](),
    )
    files = rendered(skill)
    assert FrozenList.of(files) == (SKILL_MD, EXAMPLES_MD)
    text = files.get(SKILL_MD, "")
    examples = files.get(EXAMPLES_MD, "")
    assert text.startswith(HEAD)
    assert "## Naming\n\n- name what it holds (`name-it`)\n" in text
    assert "## Immutability\n\n- use a tuple (`freeze-it`)\n" in text
    assert examples.endswith(FROZEN_EXAMPLE)
    assert "name-it" not in examples


def test_a_rule_without_a_note_or_topic_is_named_with_what_it_lacks() -> None:
    assert FrozenList.of(unguided((NAMED, BARE))) == (
        "rules/bare.yml: bare has no topic; fix: give it a topic",
    )


def test_drift_names_each_skill_file_that_differs_or_is_missing() -> None:
    wanted = FrozenOrderedDict.of({SKILL_MD: "new\n", EXAMPLES_MD: "same\n"})
    committed = FrozenOrderedDict.of({SKILL_MD: "old\n", EXAMPLES_MD: "same\n"})
    outcome = drifted(wanted, committed=committed)
    assert outcome.status == 1
    assert outcome.findings == (
        Finding(
            rule="skills",
            message=(
                "differs from what `checks skills` writes; fix: run"
                " `checks skills`"
            ),
            path=SKILL_MD,
        ),
    )
    assert drifted(wanted, committed=wanted).status == 0


def test_a_core_rule_renders_under_core_modules_with_the_settings_that_name_them() -> (
    None
):
    [skill] = skills(
        (NAMED, PURE_CORE),
        profiles=FrozenOrderedDict[str, FrozenList[Profile]](),
        settings=FrozenOrderedDict.of({"python": (SETTINGS,)}),
    )
    assert FrozenList.of(skill.guidance) == (Topic.NAMING,)
    text = rendered(skill).get(SKILL_MD, "")
    assert (
        "## In core modules\n\nThese rules apply only to core modules. A core"
        " module imports only core modules, the pure standard library modules"
        " and what its part's `[tool.standards] pure` lists. The project's"
        " settings say which modules are core:\n\n- In `app`, the layer"
        " contracts in `app/pyproject.toml` make `app.core` and `app.model`"
        " core, and `[tool.standards] pure` lists `yaml`.\n\n### Imports\n\n-"
        " import only core modules (`PUR001`)\n"
    ) in text
    assert text.index("## Naming") < text.index("## In core modules")


def test_a_part_with_no_declared_pure_modules_says_so() -> None:
    [skill] = skills(
        (),
        profiles=FrozenOrderedDict.of({"python": ()}),
        settings=FrozenOrderedDict.of({
            "python": (
                amend(
                    SETTINGS,
                    to(
                        CoreSettings,
                        modules=FrozenOrderedSet(module_name("app.core")),
                        pure=FrozenList(),
                    ),
                ),
            ),
        }),
    )
    assert (
        "- In `app`, the layer contracts in `app/pyproject.toml` make"
        " `app.core` core.\n"
    ) in rendered(skill).get(SKILL_MD, "")


def test_a_skill_without_core_rules_or_settings_has_no_core_section() -> None:
    [skill] = skills(
        (NAMED,),
        profiles=FrozenOrderedDict[str, FrozenList[Profile]](),
        settings=FrozenOrderedDict[str, FrozenList[CoreSettings]](),
    )
    assert "In core modules" not in rendered(skill).get(SKILL_MD, "")


def test_a_skill_without_examples_writes_no_examples_file() -> None:
    [skill] = skills(
        (NAMED,),
        profiles=FrozenOrderedDict[str, FrozenList[Profile]](),
        settings=FrozenOrderedDict[str, FrozenList[CoreSettings]](),
    )
    files = rendered(skill)
    assert FrozenList.of(files) == (SKILL_MD,)
    assert "examples.md" not in files.get(SKILL_MD, "")
