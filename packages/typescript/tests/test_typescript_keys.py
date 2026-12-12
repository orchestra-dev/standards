from itertools import accumulate, pairwise, starmap
from pathlib import Path
from typing import Final, final
lazy from collections.abc import Mapping, Sequence

from checks.plan import reads
from checks.plan.reads import Keying, named
from checks.runtime.holds import Claiming, Opened, claims_of, keyed, opened
from librarian.core.keys import Part
from librarian.core.tree import File, RepoPath, parse_path
from librarian.shell.interfaces.library import Keys
from standards_testkit.worktrees import tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict
from std.record import record

from standards_typescript.languages.typescript import (
    FORMAT,
    LINT,
    TYPES_KEYING,
    UNUSED_KEYING,
)

EXCEPTIONS: Final = """\
[[exception]]
path = "src/a.ts"
rule = "oxlint/eslint/no-console"
reason = "a CLI"

[[exception]]
path = "src/b.ts"
rule = "oxlint/eslint/no-console"
reason = "a CLI"
"""
A_SOURCE: Final = """\
import { h } from "./b";

export function f(): number {
  return h();
}

export function g(): number {
  return 2;
}
"""
A_CALLING_K: Final = 'import { k } from "./c";\n' + A_SOURCE.replace(
    "return 2", "return k()"
)
B_SOURCE: Final = "export function h(): number {\n  return 3;\n}\n"
C_SOURCE: Final = "export function k(): number {\n  return 4;\n}\n"
TEST_SOURCE: Final = """\
import { f } from "./a";

export function checked(): boolean {
  return f() === 3;
}
"""
LIB_MANIFEST: Final = (
    '{"name": "lib", "description": "d", "standards": {"layer": "core"}}\n'
)
SOURCES: Final = FrozenOrderedDict({
    "package.json": '{"name": "p", "type": "module"}\n',
    "lib/package.json": LIB_MANIFEST,
    "tsconfig.json": '{"compilerOptions": {"strict": true}}\n',
    ".oxfmtrc.json": '{"printWidth": 80}\n',
    "oxlint.config.ts": "export default {};\n",
    "exceptions.toml": EXCEPTIONS,
    "src/a.ts": A_SOURCE,
    "src/b.ts": B_SOURCE,
    "src/c.ts": C_SOURCE,
    "src/a.test.ts": TEST_SOURCE,
    "README.md": "# p\n",
})
SUBJECTS: Final = ("src/a.ts", "src/b.ts")
ALL_SYMBOLS: Final = (
    "src/a.ts::<toplevel>",
    "src/a.ts::f",
    "src/a.ts::g",
    "src/b.ts::<toplevel>",
    "src/b.ts::h",
)


@final
@record
class Edit:
    path: str
    old: str
    new: str


ROOT: Final = Part(path=RepoPath(parts=FrozenList()))


def file_at(keys: Keys, text: str) -> File:
    path = parse_path(text)
    assert isinstance(path, RepoPath)
    found = keys.tree.file(path)
    assert isinstance(found, File)
    return found


def keys_of(
    keys: Keys, *, keying: Keying, subjects: Sequence[str]
) -> FrozenOrderedDict[str, str]:
    found = keyed(
        claims_of(
            Claiming(
                check="typescript check", keying=keying, checkers=FrozenList()
            ),
            library=Opened(keys=keys, part=ROOT),
            files=FrozenList(file_at(keys, each) for each in subjects),
            pins=FrozenOrderedDict(),
        ),
        keys=keys,
    )
    return FrozenOrderedDict(
        (named(each.unit.subject), each.key) for each in found.keyed
    )


def changed(
    before: Mapping[str, str], after: Mapping[str, str]
) -> FrozenList[str]:
    assert before.keys() == after.keys()
    return FrozenList(
        sorted(name for name, old in before.items() if after.get(name) != old)
    )


def edited(root: Path, keys: Keys, *, edit: Edit) -> Keys:
    text = (root / edit.path).read_text(encoding="utf-8")
    assert edit.old in text
    write(
        root,
        files=FrozenOrderedDict({
            edit.path: text.replace(edit.old, edit.new, 1)
        }),
    )
    fresh = keys.refreshed()
    assert isinstance(fresh, Keys)
    return fresh


def radius(
    root: Path,
    *,
    keying: Keying,
    edits: Sequence[Edit],
    subjects: Sequence[str] = SUBJECTS,
) -> FrozenList[FrozenList[str]]:
    found = opened(tracked_project(root, files=SOURCES), root=root)
    assert isinstance(found, Opened)
    states = accumulate(
        edits,
        lambda keys, edit: edited(root, keys, edit=edit),
        initial=found.keys,
    )
    keyings = (
        keys_of(keys, keying=keying, subjects=subjects) for keys in states
    )
    return FrozenList(starmap(changed, pairwise(keyings)))


def test_lint_keys_follow_the_symbol_its_file_exceptions_and_layers(
    tmp_path: Path,
) -> None:
    assert radius(
        tmp_path,
        keying=LINT,
        edits=(
            Edit(path="src/a.ts", old="return 2", new="return 20"),
            Edit(
                path="exceptions.toml",
                old='reason = "a CLI"',
                new='reason = "a tool"',
            ),
            Edit(path="README.md", old="# p", new="# q"),
            Edit(
                path="lib/package.json",
                old='"description": "d"',
                new='"description": "e"',
            ),
            Edit(
                path="lib/package.json",
                old='"layer": "core"',
                new='"layer": "shell"',
            ),
            Edit(
                path="lib/package.json",
                old='"name": "lib"',
                new='"name": "base"',
            ),
        ),
    ) == (
        ("src/a.ts::g",),
        ("src/a.ts::<toplevel>", "src/a.ts::f", "src/a.ts::g"),
        (),
        (),
        ALL_SYMBOLS,
        ALL_SYMBOLS,
    )


def test_format_keys_follow_the_file_and_the_formatter_config(
    tmp_path: Path,
) -> None:
    assert radius(
        tmp_path,
        keying=FORMAT,
        edits=(
            Edit(path="src/b.ts", old="return 3", new="return 30"),
            Edit(path=".oxfmtrc.json", old="80", new="100"),
        ),
    ) == (("src/b.ts",), ("src/a.ts", "src/b.ts"))


def test_types_keys_follow_the_symbol_and_the_signatures_it_uses(
    tmp_path: Path,
) -> None:
    assert radius(
        tmp_path,
        keying=TYPES_KEYING,
        edits=(
            Edit(path="src/a.ts", old="return 2", new="return 20"),
            Edit(path="src/b.ts", old="return 3", new="return 30"),
            Edit(path="src/b.ts", old="h(): number", new="h(): string"),
            Edit(path="tsconfig.json", old="true", new="false"),
        ),
    ) == (
        ("src/a.ts::g",),
        ("src/b.ts::h",),
        ("src/a.ts::f", "src/b.ts::h"),
        ALL_SYMBOLS,
    )


def test_unused_keys_follow_the_symbol_and_its_users(tmp_path: Path) -> None:
    assert radius(
        tmp_path,
        keying=UNUSED_KEYING,
        edits=(
            Edit(path="src/b.ts", old="return 3", new="return 30"),
            Edit(path="src/a.ts", old=A_SOURCE, new=A_CALLING_K),
        ),
        subjects=("src/a.ts", "src/b.ts", "src/c.ts"),
    ) == (
        ("src/b.ts::h",),
        ("src/a.ts::<toplevel>", "src/a.ts::g", "src/c.ts::k"),
    )


def test_test_keys_follow_the_test_file_and_what_it_uses(
    tmp_path: Path,
) -> None:
    assert radius(
        tmp_path,
        keying=reads.TestRuns(),
        edits=(
            Edit(path="src/c.ts", old="return 4", new="return 40"),
            Edit(path="src/a.ts", old="return h()", new="return h() + 1"),
            Edit(path="src/a.test.ts", old="=== 3", new="=== 4"),
        ),
        subjects=("src/a.test.ts",),
    ) == ((), ("src/a.test.ts",), ("src/a.test.ts",))
