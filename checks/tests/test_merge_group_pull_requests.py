from typing import Final

from checks.runtime.merge_group_outcomes.program import PullRequest, decode

OPEN: Final = '"state": "open", "merge_commit_sha": null, "merged_at": null'
HEAD: Final = '"head": {"sha": "a4bae34"}'
LOWER: Final = '"base": {"ref": "layer-one"}'
MAIN: Final = '"base": {"ref": "main"}'


def pull(fields: str) -> PullRequest:
    return decode(f'{{"number": 2, {HEAD}, {OPEN}, {fields}}}', PullRequest)


def test_a_pull_request_based_on_main_lands_on_main() -> None:
    assert pull(MAIN).lands_on("main")


def test_an_upper_layer_of_a_stack_on_main_lands_on_main() -> None:
    assert pull(f'{LOWER}, "stack": {{{MAIN}, "number": 9}}').lands_on("main")


def test_a_pull_request_based_on_another_branch_does_not_land_on_main() -> None:
    assert not pull(LOWER).lands_on("main")
    assert not pull(f'{LOWER}, "stack": null').lands_on("main")


def test_a_stack_on_another_trunk_does_not_land_on_main() -> None:
    release = '"stack": {"base": {"ref": "release"}}'
    assert not pull(f"{LOWER}, {release}").lands_on("main")
