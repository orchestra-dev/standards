from importlib.metadata import EntryPoint

from std.result import Err
from std.schema import Malformed

from checks.runtime.package import loaded


def test_an_entry_point_must_export_a_package() -> None:
    point = EntryPoint(
        "rust",
        "checks.languages.metrics:SCC",
        "standards.languages",
    )
    assert loaded(point) == Err(
        Malformed(
            message=(
                "checks.languages.metrics:SCC is no language package; fix:"
                " register a Package under standards.languages"
            )
        )
    )
