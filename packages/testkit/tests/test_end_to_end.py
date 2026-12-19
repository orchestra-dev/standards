from std.collections import FrozenOrderedDict

from standards_testkit.end_to_end import fixture_environment


def test_a_fixture_inherits_tools_without_the_outer_checkout() -> None:
    tools = FrozenOrderedDict.of({"PATH": "/tools", "UV_CACHE_DIR": "/cache"})
    inherited = tools | FrozenOrderedDict.of({
        "LIBRARIAN_OUTCOME_SCOPE": "merge/42",
        "LIBRARIAN_OUTCOME_REVISION": "outer",
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "merge_group",
        "GITHUB_EVENT_PATH": "/outer/event.json",
        "GITHUB_SHA": "outer",
    })
    assert fixture_environment(inherited) == tools
