from checks.base.mutation import Tally, tallied


def test_a_tally_counts_each_fate() -> None:
    fates = ("killed", "survived", "killed", "uncovered", "killed")
    assert tallied(fates) == Tally(killed=3, survived=1, uncovered=1)
    assert tallied(()) == Tally()


def test_a_tally_reports_its_counts_without_a_judgement() -> None:
    assert Tally(killed=56, survived=12, uncovered=3).text() == (
        "56 killed, 12 survived, 3 untested"
    )
    assert Tally().text() == "0 killed, 0 survived, 0 untested"
