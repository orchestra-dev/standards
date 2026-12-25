from dataclasses import replace
from pathlib import Path
from typing import Final

import pytest
from standards_testkit.fakes import PASS
from standards_testkit.helpers import STANDARDS
from standards_testkit.worktrees import write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.result import Err, raised
lazy from std.collections import OrderedMapping

from checks.plan.declaration import (
    AdapterSource,
    Check,
    GuidanceSources,
    RuleUse,
)
from checks.runtime.standards_source import installed_identity, local_sources


def test_installed_identity_uses_the_consumer_s_resolved_source_revisions(
    tmp_path: Path,
) -> None:
    lock = """\
version = 1

[[package]]
name = "checks"
version = "0.1.0"
source = { git = "https://example.invalid/standards?rev=main&subdirectory=checks#1111111111111111111111111111111111111111" }

[[package]]
name = "standards-rust"
version = "0.1.0"
source = { git = "https://example.invalid/standards?rev=main&subdirectory=packages/rust#2222222222222222222222222222222222222222" }
"""
    write(tmp_path, files=FrozenOrderedDict.of({"uv.lock": lock}))
    assert installed_identity(tmp_path, language="rust") == (
        "checks@1111111111111111111111111111111111111111,"
        "standards-rust@2222222222222222222222222222222222222222"
    )


DEFINITION: Final = "config/basic/rules/sample.yml"
EXAMPLE: Final = "config/basic/tests/sample-test.yml"
UTILITY: Final = "config/basic/utils/helper.yml"
CONFIG: Final = "config/basic/sgconfig.yml"


def package(root: Path) -> AdapterSource:
    write(
        root,
        files=FrozenOrderedDict.of({
            "adapter.py": "version = 1\n",
            CONFIG: "ruleDirs: [rules]\nutilDirs: [utils]\n",
            DEFINITION: "id: sample\n",
            EXAMPLE: "valid: []\n",
            UTILITY: "id: helper\n",
            "config/other/sgconfig.yml": "ruleDirs: [rules]\n",
            "config/other/rules/extra.yml": "id: extra\n",
        }),
    )
    return AdapterSource(
        root=root,
        catalogs=FrozenList((
            root / CONFIG,
            root / "config/other/sgconfig.yml",
        )),
    )


def identities(
    adapter: AdapterSource,
    *,
    also: AdapterSource,
) -> OrderedMapping[str, str]:
    plain = Check(name="lint", run=PASS, checkers=FrozenList())
    guides = GuidanceSources(sources=FrozenList((adapter, also)))
    checks = FrozenList((
        plain,
        replace(plain, name="policy", rule_use=RuleUse.DEFINITIONS),
        replace(plain, name="scan", rule_use=RuleUse.SCAN),
        replace(plain, name="mixed", rule_use=guides),
        replace(
            plain, name="empty", rule_use=GuidanceSources(sources=FrozenList())
        ),
    ))
    captured = local_sources(
        STANDARDS, languages=FrozenOrderedDict(), adapter=adapter, checks=checks
    )
    found = raised(captured)
    return FrozenOrderedDict(
        (check.name, found.identity(check)) for check in checks
    )


@pytest.mark.parametrize(
    ("asset", "affected"),
    FrozenList((
        (DEFINITION, "policy scan mixed"),
        ("config/other/rules/extra.yml", "policy scan mixed"),
        (EXAMPLE, "mixed"),
        (UTILITY, "scan"),
        (CONFIG, "scan"),
        ("adapter.py", "lint policy scan mixed empty"),
    )),
)
def test_a_package_edit_changes_only_the_keys_of_its_readers(
    tmp_path: Path,
    asset: str,
    affected: str,
) -> None:
    left = package(tmp_path / "left")
    right = package(tmp_path / "right")
    original = identities(left, also=right)
    other = identities(right, also=left)
    path = left.root / asset
    text = path.read_text()
    _ = path.write_text(f"{text}\n")
    ours = identities(left, also=right)
    theirs = identities(right, also=left)
    changed = FrozenOrderedSet(
        key for key in original if ours.get(key) != original.get(key)
    )
    across = FrozenOrderedSet(
        key for key in other if theirs.get(key) != other.get(key)
    )
    assert changed == FrozenOrderedSet(affected.split())
    assert across == changed & FrozenOrderedSet(("mixed",))
    _ = path.write_text(text)
    assert identities(left, also=right) == original


def test_names_modes_membership_and_unknown_files_are_inputs(
    tmp_path: Path,
) -> None:
    adapter = package(tmp_path / "adapter")
    before = identities(adapter, also=adapter)
    path = adapter.root / DEFINITION
    moved = path.rename(path.with_name("renamed.yml"))
    assert identities(adapter, also=adapter) != before
    _ = moved.rename(path)
    path.chmod(0o755)
    assert identities(adapter, also=adapter) != before
    path.chmod(0o644)
    assert identities(adapter, also=adapter) == before
    new = adapter.root / "config/unclassified"
    _ = new.write_text("new input")
    added = identities(adapter, also=adapter)
    assert all(before.get(key) != added.get(key) for key in before)
    new.unlink()
    assert identities(adapter, also=adapter) == before


def test_an_unknown_provider_or_a_link_cannot_prove_a_local_key(
    tmp_path: Path,
) -> None:
    adapter = package(tmp_path / "adapter")
    check = Check(
        name="other",
        run=PASS,
        checkers=FrozenList(),
        rule_use=GuidanceSources(sources=FrozenList((None,))),
    )
    unknown = local_sources(
        STANDARDS,
        languages=FrozenOrderedDict(),
        adapter=adapter,
        checks=FrozenList((check,)),
    )
    assert isinstance(unknown, Err)
    (adapter.root / "linked").symlink_to(adapter.root / DEFINITION)
    linked = local_sources(
        STANDARDS,
        languages=FrozenOrderedDict(),
        adapter=adapter,
        checks=FrozenList(),
    )
    assert isinstance(linked, Err)
