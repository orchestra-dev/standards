from checks.base.mutation import Tally, fate_tally


def test_a_tally_counts_each_fate() -> None:
    fates = ("killed", "survived", "killed", "uncovered", "killed")
    assert fate_tally(fates) == Tally(killed=3, survived=1, uncovered=1)
    assert fate_tally(()) == Tally()


def test_a_tally_reports_its_counts_without_a_judgement() -> None:
    assert Tally(killed=56, survived=12, uncovered=3).text() == (
        "56 killed, 12 survived, 3 untested"
    )
    assert Tally().text() == "0 killed, 0 survived, 0 untested"
