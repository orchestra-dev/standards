from checks.base.values import Failed, Reason, Verdict

from standards_rust.languages.resolved_rules import incomplete


def test_both_tools_keep_their_failure_and_remedy() -> None:
    syntax = Reason(text="scan failed", fix="repair the scan")
    compiler = Reason(text="compiler missing", fix="install the compiler")
    verdict = incomplete(
        Verdict(status=Failed(reason=syntax)),
        evidence=Verdict(status=Failed(reason=compiler)),
    )
    assert verdict.status == Failed(
        reason=Reason(
            text="compiler missing\nscan failed",
            fix="install the compiler\nrepair the scan",
        )
    )
