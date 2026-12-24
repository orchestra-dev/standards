from pathlib import Path

from checks.languages.rule_files import grammar_of, head_of, shown_rule
from tests.skill_data import KEEP


def test_scans_and_guidance_follow_the_current_rule_at_the_same_path(
    tmp_path: Path,
) -> None:
    rule = tmp_path / "rule.yml"
    for text, scanned, shown in (
        (KEEP, "keep", "keep"),
        (KEEP.replace("error", "hint"), "keep", None),
        (KEEP.replace("error", "off"), "keep", None),
        (KEEP.replace("keep", "next"), "next", "next"),
        (KEEP.replace("language: python", ""), None, "keep"),
        ("id: [", None, None),
        (KEEP, "keep", "keep"),
    ):
        _ = rule.write_text(text)
        scan = head_of(text)
        guidance = shown_rule(rule)
        assert (scan.id if scan else None) == scanned
        assert (guidance.id if guidance else None) == shown


def test_an_unrecognized_language_still_identifies_the_rule() -> None:
    header = head_of(KEEP.replace("python", "unknown"))
    assert header is not None
    assert header.id == "keep"
    assert grammar_of(header) is None
