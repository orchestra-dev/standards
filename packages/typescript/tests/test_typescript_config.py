from pathlib import PurePosixPath
from typing import Final

import pytest
from checks.base.globs import parse_glob
from checks.base.schema import FrozenJsonValue
from std.codec import JsonValue
from std.collections import FrozenList, FrozenOrderedDict
from std.result import Err, Ok
from std.schema import Malformed

from standards_typescript.languages.payloads import (
    decode_inspection,
    decode_oxlint,
)
from standards_typescript.rules.config import (
    OxlintConfig,
    OxlintInheritance,
    OxlintInspection,
    OxlintOverride,
    Severity,
    oxlint_config_of,
    oxlint_inspection_of,
    rule_severity,
    severity,
)


@pytest.mark.parametrize(
    ("value", "level"),
    FrozenList((
        ("off", "off"),
        ("allow", "allow"),
        ("warn", "warn"),
        ("error", "error"),
        ("deny", "deny"),
        (0, "off"),
        (1, "warn"),
        (2, "deny"),
        (3, None),
        (-1, None),
        (True, None),
        (False, None),
        (2.0, None),
        ("on", None),
        ("Error", None),
        (None, None),
        (FrozenList(("error",)), None),
    )),
)
def test_a_setting_names_an_oxlint_severity_by_word_or_number(
    value: JsonValue,
    level: Severity | None,
) -> None:
    assert severity(value) == level


def test_a_rule_s_severity_leads_its_options() -> None:
    assert rule_severity(["error", FrozenOrderedDict.of({"max": 1})]) == "error"
    assert rule_severity([2]) == "deny"
    assert rule_severity(FrozenList()) is None
    assert rule_severity("warn") == "warn"
    assert rule_severity(FrozenOrderedDict.of({"level": "warn"})) is None


def rules(
    **settings: FrozenJsonValue,
) -> FrozenOrderedDict[str, FrozenJsonValue]:
    return FrozenOrderedDict.of(settings)


CONFIG: Final = OxlintConfig(
    categories=rules(correctness="error", style=0),
    rules=rules(eqeqeq=FrozenList(("deny", "smart"))),
    overrides=FrozenList((
        OxlintOverride(
            files=FrozenList((parse_glob("a.ts"),)), rules=rules(semi="warn")
        ),
        OxlintOverride(
            files=FrozenList((parse_glob("b.ts"),)), rules=rules(quotes=1)
        ),
    )),
)


def test_a_config_with_known_severities_is_accepted() -> None:
    assert oxlint_config_of(
        Ok(CONFIG), path=PurePosixPath(".oxlintrc.json")
    ) == Ok(CONFIG)


@pytest.mark.parametrize(
    ("config", "message"),
    FrozenList((
        (
            OxlintConfig(categories=rules(correctness="error", style="loud")),
            "categories.style has unknown Oxlint severity in 'loud'",
        ),
        (
            OxlintConfig(rules=rules(eqeqeq="warn", semi=FrozenList(("on",)))),
            "rules.semi has unknown Oxlint severity in FrozenList(('on',))",
        ),
        (
            OxlintConfig(
                overrides=FrozenList((
                    OxlintOverride(rules=rules(semi="warn")),
                    OxlintOverride(rules=rules(quotes="warn", eqeqeq=7)),
                )),
            ),
            "overrides[1].rules.eqeqeq has unknown Oxlint severity in 7",
        ),
    )),
)
def test_an_unknown_severity_is_refused_naming_where_it_is_set(
    config: OxlintConfig,
    message: str,
) -> None:
    assert oxlint_config_of(
        Ok(config), path=PurePosixPath(".oxlintrc.json")
    ) == Err(
        Malformed(message=f".oxlintrc.json: {message}"),
    )


def test_an_unreadable_config_is_refused() -> None:
    bad = Err(Malformed(message="bad"))
    assert oxlint_config_of(bad, path=PurePosixPath(".oxlintrc.json")) == bad
    assert (
        oxlint_inspection_of(
            bad,
            path=PurePosixPath("p.json"),
            standard_path=PurePosixPath("s.json"),
        )
        == bad
    )


LOUD: Final = OxlintConfig(categories=rules(style="loud"))


@pytest.mark.parametrize(
    ("inspection", "path"),
    FrozenList((
        (
            OxlintInspection(
                inheritance=OxlintInheritance.EXTENDS_STANDARD,
                project=FrozenList((CONFIG, LOUD)),
            ),
            PurePosixPath("p.json"),
        ),
        (
            OxlintInspection(
                inheritance=OxlintInheritance.EXTENDS_STANDARD,
                standard=FrozenList((CONFIG, LOUD)),
            ),
            PurePosixPath("s.json"),
        ),
    )),
)
def test_an_inspection_names_the_config_with_the_unknown_severity(
    inspection: OxlintInspection,
    path: PurePosixPath,
) -> None:
    assert oxlint_inspection_of(
        Ok(inspection),
        path=PurePosixPath("p.json"),
        standard_path=PurePosixPath("s.json"),
    ) == Err(
        Malformed(
            message=f"{path}: categories.style has unknown Oxlint severity in 'loud'",
        ),
    )


def test_an_inspection_with_known_severities_is_accepted() -> None:
    inspection = OxlintInspection(
        inheritance=OxlintInheritance.EXTENDS_STANDARD,
        project=FrozenList((CONFIG,)),
        standard=FrozenList((CONFIG,)),
    )
    assert oxlint_inspection_of(
        Ok(inspection),
        path=PurePosixPath("p.json"),
        standard_path=PurePosixPath("s.json"),
    ) == Ok(inspection)


@pytest.mark.parametrize(
    ("payload", "inheritance"),
    FrozenList((
        ('{"extendsStandard": true}', OxlintInheritance.EXTENDS_STANDARD),
        ('{"extendsStandard": false}', OxlintInheritance.STANDALONE),
    )),
)
def test_the_oxlint_inspection_wire_flag_selects_the_inheritance(
    payload: str,
    inheritance: OxlintInheritance,
) -> None:
    decoded = decode_inspection(payload)
    assert isinstance(decoded, Ok)
    assert decoded.value.inheritance is inheritance


def test_decoded_oxlint_rule_options_hold_frozen_collections() -> None:
    decoded = decode_oxlint(
        '{"rules":{"quotes":["warn",{"allow":["double"]}]}}'
    )
    assert isinstance(decoded, Ok)
    setting = decoded.value.rules.get("quotes")
    assert isinstance(setting, FrozenList)
    level, options = setting
    assert level == "warn"
    assert isinstance(options, FrozenOrderedDict)
    allowed = options.get("allow")
    assert isinstance(allowed, FrozenList)
    assert allowed == ("double",)
