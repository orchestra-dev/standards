from standards_testkit.helpers import dotted

from checks.base.items import UNNAMED, item_at, listed


def test_an_item_with_no_segments_is_unnamed() -> None:
    assert item_at(()) == UNNAMED


def test_an_item_with_segments_is_named_by_them() -> None:
    assert item_at(("Store", "load")) == dotted("Store.load")


def test_a_named_item_is_listed_by_its_dotted_path() -> None:
    assert listed(dotted("Store.load"), names=("Store.load",))
    assert not listed(dotted("Store.drop"), names=("Store.load",))


def test_an_unnamed_item_is_listed_by_no_name() -> None:
    assert not listed(UNNAMED, names=("",))
