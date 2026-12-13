from collections.abc import Iterable, Mapping, Sequence
from functools import partial
from itertools import accumulate, pairwise
from operator import contains
from pathlib import Path, PurePosixPath
from typing import Final, final

import librarian.core.tree
from librarian.core import selection
from librarian.core.digests import Digest
from librarian.core.edges import Edge, EdgeKind
from librarian.core.holds import Aspect, CheckRun, Claimed, Read, fingerprints
from librarian.core.keys import (
    KEY_FORMAT,
    CheckName,
    Key,
    KeySession,
    NameMatched,
    Part,
    Provenance,
    Scope,
    Tool,
    Version,
)
from librarian.core.recordings import Coverages
from librarian.core.selection import (
    ByField,
    ByPath,
    Closure,
    Defines,
    Dependencies,
    Exactly,
    Graph,
    Locked,
    Minus,
    One,
    Settings,
    Under,
    Union,
    UnknownName,
    UsedBy,
    Uses,
    all_symbols,
    import_graph,
)
from librarian.core.settings import ConfigKey, KeyPath, key_path
from librarian.core.symbols import (
    Function,
    Position,
    QualName,
    Span,
    Symbol,
    SymbolId,
    TopLevel,
    parse_qualname,
    parse_symbol_id,
)
from librarian.core.tree import (
    Directory,
    File,
    FileTree,
    RepoPath,
    Segment,
    file_tree,
    parse_path,
)
from librarian.shell.interfaces.library import Keys
from standards_testkit.fakes import FakeKeys
from standards_testkit.helpers import PINS
from standards_testkit.worktrees import track, tracked_project, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import record

from checks.plan import reads
from checks.plan.attribution import Untracked
from checks.plan.reads import (
    CORPUS,
    EXCEPTED,
    AtRoot,
    Base,
    Body,
    Checker,
    Claims,
    Companion,
    Companions,
    Config,
    ConfigCompanion,
    ConfigText,
    Corpus,
    Covered,
    DependencyClosure,
    FieldKeyed,
    Grain,
    Held,
    Keyed,
    LockedImports,
    ModuleBody,
    Named,
    Nearest,
    PathKeyed,
    Signatures,
    Subject,
    Unit,
    Users,
    WholeFile,
    WholePart,
    nearest,
)
from checks.runtime.holds import (
    CHECKER,
    Claim,
    Claiming,
    NoLibrarian,
    Opened,
    checker_read,
    claimed_of,
    claims_of,
    files_in,
    keyed,
    located,
    locates_of,
    opened,
    owner_in,
    part_at,
    pins_of,
    reads_of,
    run_of,
    subjects_of,
    untracked_named,
    with_input,
)


def ok_key(text: str) -> KeyPath:
    found = key_path(text)
    assert isinstance(found, KeyPath)
    return found


def ok_path(text: str) -> RepoPath:
    found = parse_path(text)
    assert isinstance(found, RepoPath)
    return found


PYPROJECT: Final = Segment("pyproject.toml")
RUFF: Final = ok_key("tool.ruff")
IGNORES: Final = ok_key("tool.ruff.lint.per-file-ignores")
FORMAT: Final = ok_key("tool.ruff.format")
TYPED: Final = FrozenOrderedSet((EdgeKind.CALL, EdgeKind.TYPE))
LINT: Final = Claims(
    grain=Grain.SYMBOL,
    readings=FrozenList((
        Body(),
        ModuleBody(),
        Config(
            file=Nearest(name=PYPROJECT),
            under=RUFF,
            without=FrozenList((IGNORES, FORMAT)),
        ),
        PathKeyed(file=Nearest(name=PYPROJECT), under=IGNORES),
    )),
)
ROOT_CONFIG: Final = """\
[tool.ruff]
line-length = 80

[tool.ruff.lint.per-file-ignores]
"src/a.py" = ["E501"]
"src/b.py" = ["E402"]
"""
A_SOURCE: Final = """\
import os


def f():
    return 1


def g():
    return 2
"""
B_SOURCE: Final = "def h():\n    return 3\n"
SOURCES: Final = FrozenOrderedDict({
    "pyproject.toml": ROOT_CONFIG,
    "src/a.py": A_SOURCE,
    "src/b.py": B_SOURCE,
    "src/inner/pyproject.toml": "[tool.ruff]\nline-length = 90\n",
    "src/inner/c.py": "def k():\n    return 4\n",
    "README.md": "# r\n",
    "src/exceptions.toml": '[[exception]]\npath = "src/a.py"\n',
})
FAKE: Final = FakeKeys.of(SOURCES)

SRC: Final = Part(path=ok_path("src"))


def file_at(keys: FakeKeys | Keys, text: str) -> File:
    found = keys.tree.file(ok_path(text))
    assert isinstance(found, File)
    return found


def symbols(keys: FakeKeys | Keys, text: str) -> FrozenList[Held]:
    file = file_at(keys, text)
    found = keys.symbols_in(file)
    assert isinstance(found, FrozenList)
    return FrozenList(Held(file=file, symbol=symbol) for symbol in found)


def named(keys: FakeKeys | Keys, text: str, *, name: str) -> Held:
    return next(
        held
        for held in symbols(keys, text)
        if isinstance(held.symbol, Function) and held.symbol.id.name == name
    )


def toplevel(keys: FakeKeys | Keys, text: str) -> Held:
    return next(
        held
        for held in symbols(keys, text)
        if isinstance(held.symbol, TopLevel)
    )


def settings(file: File, under: KeyPath) -> Settings:
    return Settings(of=Exactly(file=file), under=under)


TOOLS: Final = FrozenList(("RUFF",))


def run_at(subject: Subject) -> CheckRun:
    return run_of(
        "python lint",
        subject=subject,
        part=SRC,
        pins=pins_of(TOOLS, pins=PINS, toolchain="uv 1"),
    )


def test_symbol_claims_hold_every_symbol_of_each_file() -> None:
    files = (file_at(FAKE, "src/a.py"), file_at(FAKE, "src/b.py"))

    assert subjects_of(LINT, keys=FAKE, files=files, part=SRC) == (
        *symbols(FAKE, "src/a.py"),
        *symbols(FAKE, "src/b.py"),
    )


def test_covered_subjects_leave_out_the_module_body() -> None:
    files = (file_at(FAKE, "src/a.py"),)

    assert subjects_of(
        Covered(readings=FrozenList()), keys=FAKE, files=files, part=SRC
    ) == (named(FAKE, "src/a.py", name="f"), named(FAKE, "src/a.py", name="g"))


def test_covered_subjects_leave_out_mounted_dependencies() -> None:
    mounted = FakeKeys.of(
        FrozenOrderedDict({"@deps/lib/lib.py": "def f():\n    return 1\n"})
    )
    files = (file_at(mounted, "@deps/lib/lib.py"),)

    assert not subjects_of(
        Covered(readings=FrozenList()), keys=mounted, files=files, part=SRC
    )


def test_file_tests_and_corpus_keyings_have_their_own_subjects() -> None:
    file = file_at(FAKE, "README.md")

    assert (
        subjects_of(
            Claims(grain=Grain.FILE, readings=FrozenList()),
            keys=FAKE,
            files=(file,),
            part=SRC,
        ),
        subjects_of(reads.TestRuns(), keys=FAKE, files=(file,), part=SRC),
        subjects_of(
            Corpus(readings=FrozenList()), keys=FAKE, files=(file,), part=SRC
        ),
    ) == (
        FrozenList((WholeFile(file=file),)),
        FrozenList((reads.TestFile(file=file),)),
        FrozenList((WholePart(part=SRC),)),
    )


def test_lint_reads_its_body_module_and_the_nearest_ruff_settings() -> None:
    subject = named(FAKE, "src/a.py", name="f")
    root = file_at(FAKE, "pyproject.toml")

    assert reads_of(LINT, subject=subject, keys=FAKE) == (
        Read(selection=One(symbol=subject.symbol), aspect=Aspect.BODY),
        Read(
            selection=One(symbol=toplevel(FAKE, "src/a.py").symbol),
            aspect=Aspect.BODY,
        ),
        Read(
            selection=Minus(
                base=settings(root, RUFF),
                without=Union(
                    parts=FrozenList((
                        settings(root, IGNORES),
                        settings(root, FORMAT),
                    ))
                ),
            ),
            aspect=Aspect.BODY,
        ),
        Read(
            selection=ByPath(
                of=settings(root, IGNORES), files=Exactly(file=subject.file)
            ),
            aspect=Aspect.BODY,
        ),
    )


def test_the_nearest_config_is_the_closest_one_above_the_file() -> None:
    subject = WholeFile(file=file_at(FAKE, "src/inner/c.py"))
    readings = FrozenList(
        Config(file=config, under=RUFF, without=FrozenList())
        for config in (Nearest(name=PYPROJECT), AtRoot(name=PYPROJECT))
    )

    assert reads_of(Corpus(readings=readings), subject=subject, keys=FAKE) == (
        Read(
            selection=settings(file_at(FAKE, "src/inner/pyproject.toml"), RUFF),
            aspect=Aspect.BODY,
        ),
        Read(
            selection=settings(file_at(FAKE, "pyproject.toml"), RUFF),
            aspect=Aspect.BODY,
        ),
    )


def test_a_part_reads_the_config_in_its_own_folder() -> None:
    reading = Config(
        file=Nearest(name=PYPROJECT), under=RUFF, without=FrozenList()
    )
    inner = Part(path=ok_path("src/inner"))

    assert reads_of(
        Corpus(readings=FrozenList((reading,))),
        subject=WholePart(part=inner),
        keys=FAKE,
    ) == (
        Read(
            selection=settings(file_at(FAKE, "src/inner/pyproject.toml"), RUFF),
            aspect=Aspect.BODY,
        ),
    )


def test_exceptions_and_config_text_read_the_nearest_file() -> None:
    subject = WholeFile(file=file_at(FAKE, "src/a.py"))
    exceptions = file_at(FAKE, "src/exceptions.toml")
    readings = FrozenList((
        EXCEPTED,
        ConfigText(file=nearest("pyproject.toml")),
    ))

    assert reads_of(Corpus(readings=readings), subject=subject, keys=FAKE) == (
        Read(
            selection=ByField(
                of=settings(exceptions, EXCEPTED.under),
                field=EXCEPTED.field,
                files=Exactly(file=subject.file),
            ),
            aspect=Aspect.BODY,
        ),
        Read(
            selection=Exactly(file=file_at(FAKE, "pyproject.toml")),
            aspect=Aspect.BODY,
        ),
    )


def test_a_missing_config_file_reads_nothing() -> None:
    subject = WholeFile(file=file_at(FAKE, "src/a.py"))
    readings = FrozenList((
        Config(
            file=AtRoot(name=Segment("absent.toml")),
            under=RUFF,
            without=FrozenList(),
        ),
        PathKeyed(file=Nearest(name=Segment("absent.toml")), under=IGNORES),
    ))

    assert reads_of(Corpus(readings=readings), subject=subject, keys=FAKE) == ()


def test_edges_and_locks_read_around_the_subject() -> None:
    subject = named(FAKE, "src/a.py", name="f")
    own = One(symbol=subject.symbol)

    assert reads_of(
        Covered(
            readings=FrozenList((
                Signatures(kinds=TYPED),
                Users(),
                LockedImports(),
            ))
        ),
        subject=subject,
        keys=FAKE,
    ) == (
        Read(
            selection=Uses(of=own, within=FAKE.all_symbols, kinds=TYPED),
            aspect=Aspect.SIGNATURE,
        ),
        Read(
            selection=UsedBy(of=own, within=FAKE.all_symbols),
            aspect=Aspect.PRESENCE,
        ),
        Read(selection=Locked(of=own), aspect=Aspect.BODY),
    )


def test_field_keyed_settings_read_the_entries_naming_the_file() -> None:
    subject = WholeFile(file=file_at(FAKE, "src/a.py"))
    reading = FieldKeyed(
        file=Nearest(name=PYPROJECT), under=RUFF, field=ConfigKey("path")
    )

    assert reads_of(
        Claims(grain=Grain.FILE, readings=FrozenList((reading,))),
        subject=subject,
        keys=FAKE,
    ) == (
        Read(
            selection=ByField(
                of=Settings(
                    of=Exactly(file=file_at(FAKE, "pyproject.toml")), under=RUFF
                ),
                field=ConfigKey("path"),
                files=Exactly(file=subject.file),
            ),
            aspect=Aspect.BODY,
        ),
    )


def test_a_dependency_closure_walks_from_the_subjects_place() -> None:
    folder = FAKE.tree.directory(SRC.path)
    assert isinstance(folder, Directory)

    assert reads_of(
        Corpus(readings=FrozenList((DependencyClosure(),))),
        subject=WholePart(part=SRC),
        keys=FAKE,
    ) == (
        Read(
            selection=Closure(step=Dependencies(of=Under(directory=folder))),
            aspect=Aspect.BODY,
        ),
    )


def test_a_whole_part_reads_everything_under_its_folder() -> None:
    folder = FAKE.tree.directory(SRC.path)
    assert isinstance(folder, Directory)
    keying = Corpus(
        readings=FrozenList((Body(), ModuleBody(), Companions(find=linking)))
    )
    subject = WholePart(part=SRC)
    locates = locates_of(keying)

    assert reads_of(
        keying,
        subject=subject,
        keys=FAKE,
        found=located(keying, subject=subject, locates=locates),
    ) == (Read(selection=Under(directory=folder), aspect=Aspect.BODY),)


def test_an_untracked_part_reads_nothing() -> None:
    assert reads_of(
        Corpus(readings=FrozenList((Body(),))),
        subject=WholePart(part=Part(path=ok_path("absent"))),
        keys=FAKE,
    ) == (Read(selection=Union(parts=FrozenList()), aspect=Aspect.BODY),)


def linked(file: File) -> FrozenList[reads.Found]:
    assert file == file_at(FAKE, "src/a.py")
    return FrozenList((
        Companion(path=ok_path("src/b.py"), aspect=reads.Aspect.PRESENCE),
        Companion(path=ok_path("README.md"), aspect=reads.Aspect.CONTENT),
        Companion(path=ok_path("gone.md"), aspect=reads.Aspect.CONTENT),
        ConfigCompanion(path=ok_path("pyproject.toml"), under=RUFF),
        ConfigCompanion(path=ok_path("gone.toml"), under=RUFF),
    ))


def linking() -> reads.Locate:
    return linked


def test_companions_read_each_tracked_file_and_setting_they_name() -> None:
    subject = WholeFile(file=file_at(FAKE, "src/a.py"))
    keying = Claims(
        grain=Grain.FILE, readings=FrozenList((Companions(find=linking),))
    )
    locates = locates_of(keying)

    assert reads_of(
        keying,
        subject=subject,
        keys=FAKE,
        found=located(keying, subject=subject, locates=locates),
    ) == (
        Read(
            selection=Exactly(file=file_at(FAKE, "src/b.py")),
            aspect=Aspect.PRESENCE,
        ),
        Read(
            selection=Exactly(file=file_at(FAKE, "README.md")),
            aspect=Aspect.BODY,
        ),
        Read(
            selection=settings(file_at(FAKE, "pyproject.toml"), RUFF),
            aspect=Aspect.BODY,
        ),
    )


def test_a_run_pins_its_own_tools_and_toolchain_alone() -> None:
    subject = WholeFile(file=file_at(FAKE, "src/a.py"))

    assert run_at(subject) == CheckRun(
        check=CheckName("python lint"),
        scope=Scope(path=ok_path("src/a.py"), part=SRC),
        pins=FrozenOrderedDict({
            Tool("RUFF"): Version(PINS.RUFF),
            Tool("toolchain"): Version("uv 1"),
        }),
    )


def test_a_check_that_runs_no_toolchain_is_not_pinned_by_it() -> None:
    assert pins_of(TOOLS, pins=PINS, toolchain=None) == FrozenOrderedDict({
        Tool("RUFF"): Version(PINS.RUFF)
    })


CHECKERS: Final = FrozenList((
    Checker(module="checks.judge", qualname="judge"),
))


def test_keyed_keys_each_subject_over_its_reads_and_its_checker() -> None:
    subject = named(FAKE, "src/a.py", name="f")
    run = run_at(subject)
    found = (
        *reads_of(LINT, subject=subject, keys=FAKE),
        checker_read(CHECKERS, tree=FAKE.tree),
    )
    claim = Claim(keying=LINT, subject=subject, run=run, checkers=CHECKERS)

    assert keyed((claim,), keys=FAKE).keyed == FrozenList((
        Keyed(
            unit=Unit(check=CheckName("python lint"), subject=subject),
            key=FAKE.key(run, reads=found),
        ),
    ))


def defined(module: str, qualname: str) -> selection.Named:
    found = parse_qualname(qualname)
    assert isinstance(found, QualName)
    return selection.Named(module=module, qualname=found)


def test_a_checker_read_walks_what_the_check_function_calls() -> None:
    checker = defined("checks.judge", "judge")
    uses = Uses(of=Union(parts=FrozenList((checker,))), within=FAKE.all_symbols)

    assert checker_read(CHECKERS, tree=FAKE.tree) == Read(
        selection=Union(parts=FrozenList((checker, Closure(step=uses)))),
        aspect=Aspect.BODY,
    )


@final
@record
class Renamed:
    fake: FakeKeys

    @property
    def tree(self) -> FileTree:
        return self.fake.tree

    @property
    def all_symbols(self) -> Defines:
        return self.fake.all_symbols

    def symbols_in(
        self, file: File
    ) -> FrozenList[Symbol] | librarian.core.tree.Untracked:
        return self.fake.symbols_in(file)

    def owner(
        self, file: File, *, line: int
    ) -> Symbol | librarian.core.tree.Untracked:
        return self.fake.owner(file, line=line)

    @staticmethod
    def keys(
        claims: Iterable[Claimed],
    ) -> FrozenOrderedDict[Claimed, UnknownName]:
        unknown = UnknownName(name=defined("checks.judge", "judge"))
        return FrozenOrderedDict((claim, unknown) for claim in claims)

    def test_key(self, run: CheckRun, *, test: File) -> Key:
        return self.fake.test_key(run, test=test)

    def coverages(self, subjects: Iterable[Symbol]) -> Coverages:
        return self.fake.coverages(subjects)

    def covered_keys(
        self, run: CheckRun, *, coverages: Coverages
    ) -> FrozenOrderedDict[Symbol, Key]:
        return self.fake.covered_keys(run, coverages=coverages)


def test_a_renamed_check_function_fails_instead_of_reusing_a_pass() -> None:
    subject = named(FAKE, "src/a.py", name="f")
    claim = Claim(
        keying=LINT, subject=subject, run=run_at(subject), checkers=CHECKERS
    )

    found = keyed((claim,), keys=Renamed(fake=FAKE))

    (line,) = found.unknown
    assert found.keyed == ()
    assert line.startswith("python lint: checks.judge:judge names no symbol")


def test_a_checker_installed_from_a_registry_is_still_named_in_the_read() -> (
    None
):
    registry = FrozenList((Checker(module="pytest", qualname="main"),))

    read = checker_read(registry, tree=FAKE.tree)

    assert isinstance(read.selection, Union)
    assert defined("pytest", "main") in read.selection.parts


def test_test_runs_key_a_test_file_by_its_recording_and_its_checker() -> None:
    test = reads.TestFile(file=file_at(FAKE, "src/b.py"))
    other = WholeFile(file=file_at(FAKE, "src/b.py"))
    tested, plain = run_at(test), run_at(other)
    claims = FrozenList(
        Claim(
            keying=reads.TestRuns(), subject=subject, run=run, checkers=CHECKERS
        )
        for subject, run in ((test, tested), (other, plain))
    )

    checker = checker_read(CHECKERS, tree=FAKE.tree)
    read = FAKE.key(tested, reads=(checker,))

    assert FrozenList(each.key for each in keyed(claims, keys=FAKE).keyed) == (
        FAKE.test_key(
            with_input(tested, name=CHECKER, key=read), test=test.file
        ),
        FAKE.key(plain, reads=(checker,)),
    )


def test_a_symbol_owner_places_a_line_on_the_symbol_that_holds_it() -> None:
    owner = owner_in(FAKE, grain=Grain.SYMBOL)
    path = PurePosixPath("src/a.py")

    assert (
        owner(path, line=5),
        owner(path, line=None),
        owner(PurePosixPath("src/gone.py"), line=1),
        owner(PurePosixPath("../out.py"), line=1),
    ) == (
        FrozenList((named(FAKE, "src/a.py", name="f"),)),
        symbols(FAKE, "src/a.py"),
        Untracked(),
        Untracked(),
    )


def test_a_file_owner_places_any_line_on_the_whole_file() -> None:
    owner = owner_in(FAKE, grain=Grain.FILE)

    assert owner(PurePosixPath("src/a.py"), line=5) == (
        WholeFile(file=file_at(FAKE, "src/a.py")),
    )


def test_a_line_in_a_file_librarian_has_not_read_is_untracked() -> None:
    unread = FakeKeys(tree=FAKE.tree, sources=FrozenOrderedDict())
    owner = owner_in(unread, grain=Grain.SYMBOL)

    assert owner(PurePosixPath("src/a.py"), line=5) == Untracked()


def test_opening_outside_a_checkout_has_no_librarian(tmp_path: Path) -> None:
    assert opened(tmp_path, root=tmp_path) == NoLibrarian(project=tmp_path)


NO_CHECKERS: Final[FrozenList[Checker]] = FrozenList()


def lint_keys(
    keys: Keys, *, checkers: Sequence[Checker] = NO_CHECKERS
) -> FrozenOrderedDict[str, str]:
    files = (file_at(keys, "src/a.py"), file_at(keys, "src/b.py"))
    found = keyed(
        claims_of(
            Claiming(
                check="python lint", keying=LINT, checkers=FrozenList(checkers)
            ),
            library=Opened(keys=keys, part=SRC),
            files=files,
            pins=run_at(WholePart(part=SRC)).pins,
        ),
        keys=keys,
    ).keyed
    return FrozenOrderedDict(
        (str(each.unit.subject.symbol.id), each.key)
        for each in found
        if isinstance(each.unit.subject, Held)
    )


def changed(
    before: Mapping[str, str], after: Mapping[str, str]
) -> FrozenList[str]:
    assert before.keys() == after.keys()
    return FrozenList(
        sorted(name for name, old in before.items() if after.get(name) != old)
    )


def refreshed(keys: Keys) -> Keys:
    found = keys.refreshed()
    assert isinstance(found, Keys)
    return found


def test_a_body_edit_or_an_ignore_edit_changes_only_the_keys_it_reaches(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)
    first = opened(root, root=root)
    assert isinstance(first, Opened)
    assert first.part == Part(path=RepoPath(parts=FrozenList()))
    before = lint_keys(first.keys)
    write(
        root,
        files=FrozenOrderedDict({
            "src/a.py": A_SOURCE.replace("return 1", "return 10")
        }),
    )
    edited = refreshed(first.keys)
    body = lint_keys(edited)
    write(
        root,
        files=FrozenOrderedDict({
            "pyproject.toml": ROOT_CONFIG.replace("E402", "E731")
        }),
    )
    ignore = lint_keys(refreshed(edited))

    assert (changed(before, body), changed(body, ignore)) == (
        FrozenList(("src/a.py::f",)),
        FrozenList(("src/b.py::<toplevel>", "src/b.py::h")),
    )


NAMED: Final = Corpus(
    readings=FrozenList((
        Named(
            base=Base.PART,
            paths=FrozenList(
                PurePosixPath(path) for path in ("inner", "a.py", "absent")
            ),
        ),
        Named(base=Base.ROOT, paths=FrozenList((PurePosixPath("README.md"),))),
    ))
)


def test_named_folders_and_files_read_under_the_part_or_the_root() -> None:
    inner = FAKE.tree.directory(ok_path("src/inner"))
    assert isinstance(inner, Directory)

    assert reads_of(NAMED, subject=WholePart(part=SRC), keys=FAKE) == (
        Read(selection=Under(directory=inner), aspect=Aspect.BODY),
        Read(
            selection=Exactly(file=file_at(FAKE, "src/a.py")),
            aspect=Aspect.BODY,
        ),
        Read(
            selection=Exactly(file=file_at(FAKE, "README.md")),
            aspect=Aspect.BODY,
        ),
    )


UNTRACKED: Final = (
    "is no folder or file Git tracks; fix: name a tracked folder or file by"
    " its path from"
)
SPECS: Final = Corpus(
    readings=FrozenList((
        Named(
            base=Base.ROOT,
            paths=FrozenList((PurePosixPath("src"), PurePosixPath("docs"))),
            aspect=reads.Aspect.PRESENCE,
        ),
    ))
)


def test_only_named_paths_that_are_not_tracked_are_reported() -> None:
    assert (
        untracked_named(NAMED, check="python scrub", tree=FAKE.tree, part=SRC),
        untracked_named(SPECS, check="markdown", tree=FAKE.tree, part=SRC),
        untracked_named(LINT, check="python lint", tree=FAKE.tree, part=SRC),
    ) == (
        FrozenList((f"python scrub: `absent` {UNTRACKED} the part's folder",)),
        FrozenList((f"markdown: `docs` {UNTRACKED} the repository root",)),
        FrozenList(),
    )


def test_a_named_folder_read_for_presence_reads_what_it_holds() -> None:
    src = FAKE.tree.directory(ok_path("src"))
    assert isinstance(src, Directory)

    assert reads_of(SPECS, subject=WholePart(part=SRC), keys=FAKE) == (
        Read(selection=Under(directory=src), aspect=Aspect.PRESENCE),
    )


def command_key(keys: Keys) -> str:
    (found,) = keyed(
        claims_of(
            Claiming(
                check="python ip-scrub", keying=NAMED, checkers=FrozenList()
            ),
            library=Opened(keys=keys, part=SRC),
            files=(),
            pins=run_at(WholePart(part=SRC)).pins,
        ),
        keys=keys,
    ).keyed
    return found.key


def edited(keys: Keys, edit: tuple[str, str], *, root: Path) -> Keys:
    path, text = edit
    write(root, files=FrozenOrderedDict({path: text}))
    return refreshed(keys)


def test_a_command_check_rekeys_only_on_an_edit_to_what_it_names(
    tmp_path: Path,
) -> None:
    root = tracked_project(tmp_path, files=SOURCES)
    first = opened(root, root=root)
    assert isinstance(first, Opened)
    edits = (
        ("src/b.py", "def h():\n    return 30\n"),
        ("pyproject.toml", ROOT_CONFIG.replace("80", "88")),
        ("src/inner/c.py", "def k():\n    return 40\n"),
        ("src/a.py", A_SOURCE.replace("return 1", "return 10")),
        ("README.md", "# readme\n"),
    )
    found = FrozenList(
        map(
            command_key,
            accumulate(edits, partial(edited, root=root), initial=first.keys),
        )
    )

    assert FrozenList(old != new for old, new in pairwise(found)) == (
        False,
        False,
        True,
        True,
        True,
    )


def test_the_default_corpus_reads_the_whole_tree() -> None:
    assert reads_of(CORPUS, subject=WholePart(part=SRC), keys=FAKE) == (
        Read(selection=Under(directory=FAKE.tree.root), aspect=Aspect.BODY),
    )


def test_a_part_is_placed_by_its_folder_in_the_checkout(tmp_path: Path) -> None:
    assert (
        part_at(tmp_path / "a/b", root=tmp_path),
        part_at(tmp_path, root=tmp_path),
    ) == (Part(path=ok_path("a/b")), Part(path=RepoPath(parts=FrozenList())))


def test_a_part_holds_the_files_it_wants_by_their_path_inside_it() -> None:
    wanted = FrozenOrderedSet(("a.py", "inner/c.py"))

    assert files_in(FAKE.tree, part=SRC, wanted=partial(contains, wanted)) == (
        file_at(FAKE, "src/a.py"),
        file_at(FAKE, "src/inner/c.py"),
    )


def test_a_subject_is_named_by_its_file_symbol_or_part() -> None:
    file = file_at(FAKE, "src/a.py")
    assert FrozenList(
        map(
            reads.named,
            (
                WholeFile(file=file),
                reads.TestFile(file=file),
                named(FAKE, "src/a.py", name="f"),
                WholePart(part=SRC),
                WholePart(part=Part(path=RepoPath(parts=FrozenList()))),
            ),
        )
    ) == ("src/a.py", "src/a.py", "src/a.py::f", "src", ".")


CALLER: Final = (
    "from ruled.shared import helper\n\n\ndef check():\n    return helper()\n"
)
RULED: Final = FrozenOrderedDict({
    **SOURCES,
    "pyproject.toml": f'[project]\nname = "ruled"\n\n{ROOT_CONFIG}',
    "src/ruled/__init__.py": "",
    "src/ruled/first.py": CALLER,
    "src/ruled/second.py": CALLER,
    "src/ruled/shared.py": "def helper():\n    return 1\n",
})
FIRST: Final = FrozenList((Checker(module="ruled.first", qualname="check"),))
SECOND: Final = FrozenList((Checker(module="ruled.second", qualname="check"),))


def rule_keys(keys: Keys) -> FrozenOrderedDict[str, str]:
    return FrozenOrderedDict(
        (f"{rule} {name}", key)
        for rule, checkers in (("first", FIRST), ("second", SECOND))
        for name, key in lint_keys(keys, checkers=checkers).items()
    )


def rules_moved(
    tmp_path: Path, *, path: str, old: str, new: str
) -> FrozenOrderedSet[str]:
    root = tracked_project(tmp_path, files=RULED)
    first = opened(root, root=root)
    assert isinstance(first, Opened)
    before = rule_keys(first.keys)
    edit = FrozenOrderedDict(
        (name, text.replace(old, new))
        for name, text in RULED.items()
        if name == path
    )
    write(root, files=edit)
    return FrozenOrderedSet(
        rule
        for name in changed(before, rule_keys(refreshed(first.keys)))
        for rule, _, _ in (name.partition(" "),)
    )


def test_editing_one_rule_rekeys_only_that_rules_units(tmp_path: Path) -> None:
    moved = rules_moved(
        tmp_path,
        path="src/ruled/first.py",
        old="return helper()",
        new="return 2",
    )

    assert moved == FrozenOrderedSet(("first",))


def test_editing_what_both_rules_call_rekeys_both(tmp_path: Path) -> None:
    moved = rules_moved(
        tmp_path, path="src/ruled/shared.py", old="return 1", new="return 3"
    )

    assert moved == FrozenOrderedSet(("first", "second"))


def corpus_key(keys: Keys) -> str:
    (found,) = keyed(
        claims_of(
            Claiming(check="python parts", keying=CORPUS, checkers=FIRST),
            library=Opened(keys=keys, part=SRC),
            files=(),
            pins=run_at(WholePart(part=SRC)).pins,
        ),
        keys=keys,
    ).keyed
    return found.key


def test_a_new_root_doc_rekeys_only_checks_that_read_it(tmp_path: Path) -> None:
    root = tracked_project(tmp_path, files=RULED)
    first = opened(root, root=root)
    assert isinstance(first, Opened)
    lint, corpus = rule_keys(first.keys), corpus_key(first.keys)
    write(root, files=FrozenOrderedDict({"NOTES.md": "# notes\n"}))
    track(root / "NOTES.md")
    after = refreshed(first.keys)

    assert (changed(lint, rule_keys(after)), corpus_key(after) != corpus) == (
        (),
        True,
    )


MOUNTED: Final = FakeKeys.of(
    FrozenOrderedDict({
        "@deps/std/std/collections.py": "def size():\n    return 1\n",
        "src/a.py": A_SOURCE,
    })
)
EVERYWHERE: Final = Part(path=RepoPath(parts=FrozenList()))


def test_no_unit_is_made_for_a_dependency_symbol() -> None:
    found = files_in(MOUNTED.tree, part=EVERYWHERE, wanted=lambda _: True)

    assert FrozenList(str(file.path) for file in found) == ("src/a.py",)


def test_the_whole_tree_leaves_out_the_mounted_dependencies() -> None:
    deps = MOUNTED.tree.directory(ok_path("@deps"))
    assert isinstance(deps, Directory)
    whole = Minus(
        base=Under(directory=MOUNTED.tree.root), without=Under(directory=deps)
    )

    assert reads_of(
        CORPUS, subject=WholePart(part=EVERYWHERE), keys=MOUNTED
    ) == (Read(selection=whole, aspect=Aspect.BODY),)


CHECK_ID: Final = "src/ruled/sized.py::check"
SIZE_ID: Final = "@deps/std/std/collections.py::size"
UNUSED_ID: Final = "@deps/std/std/collections.py::unused"
SUBJECT_ID: Final = "src/a.py::f"
STD_TREE: Final = file_tree(
    FrozenList(
        ok_path(path)
        for path in (
            "src/a.py",
            "src/ruled/__init__.py",
            "src/ruled/sized.py",
            "@deps/std/std/__init__.py",
            "@deps/std/std/collections.py",
        )
    )
)


def function_at(text: str, *, body: str = "body") -> Function:
    found = parse_symbol_id(text)
    assert isinstance(found, SymbolId)
    return Function(
        id=found,
        parent=None,
        span=Span(
            start=Position(line=1, column=0), end=Position(line=2, column=0)
        ),
        name_at=Position(line=1, column=4),
        signature=Digest("signature"),
        body=Digest(body),
    )


def std_session(*, size: str = "body", unused: str = "body") -> KeySession:
    check, called = function_at(CHECK_ID), function_at(SIZE_ID, body=size)
    graph = Graph.of(
        import_graph((), tree=STD_TREE),
        symbols=(
            function_at(SUBJECT_ID),
            check,
            called,
            function_at(UNUSED_ID, body=unused),
        ),
        edges=(
            Edge(
                src=check.id,
                dst=called.id,
                kind=EdgeKind.CALL,
                path=check.id.path,
            ),
        ),
    )
    return KeySession(
        tree=STD_TREE,
        graph=graph,
        digests=FrozenOrderedDict(),
        provenance=Provenance(
            key_format=KEY_FORMAT,
            indexers=FrozenList(("indexer@1",)),
            index=NameMatched(),
        ),
    )


@final
@record
class Sessioned:
    session: KeySession

    @property
    def tree(self) -> FileTree:
        return self.session.tree

    @property
    def all_symbols(self) -> Defines:
        return all_symbols(self.session.tree)

    def symbols_in(
        self, file: File
    ) -> FrozenList[Symbol] | librarian.core.tree.Untracked:
        return self.session.symbols_in(file)

    def owner(
        self, file: File, *, line: int
    ) -> Symbol | librarian.core.tree.Untracked:
        return self.session.owner(file, line=line)

    def keys(
        self, claims: Iterable[Claimed]
    ) -> Mapping[Claimed, Key | UnknownName]:
        return fingerprints(FrozenList(claims), session=self.session)

    @staticmethod
    def test_key(run: CheckRun, *, test: File) -> Key:
        return Key(f"{run.check} {test.path}")

    @staticmethod
    def coverages(subjects: Iterable[Symbol]) -> Coverages:
        return FAKE.coverages(subjects)

    @staticmethod
    def covered_keys(
        run: CheckRun, *, coverages: Coverages
    ) -> FrozenOrderedDict[Symbol, Key]:
        return FAKE.covered_keys(run, coverages=coverages)


def std_key(session: KeySession) -> Key | UnknownName:
    library = Sessioned(session=session)
    subject = Held(
        file=file_at(FAKE, "src/a.py"), symbol=function_at(SUBJECT_ID)
    )
    claim = Claim(
        keying=Claims(grain=Grain.SYMBOL, readings=FrozenList((Body(),))),
        subject=subject,
        run=run_at(subject),
        checkers=SIZED_CHECK,
    )
    found = claimed_of(claim, keys=library)
    assert isinstance(found, Claimed)
    key = library.keys((found,)).get(found)
    assert key is not None
    return key


SIZED_CHECK: Final = FrozenList((
    Checker(module="ruled.sized", qualname="check"),
))


def test_a_check_rekeys_when_a_std_function_it_calls_changes_alone() -> None:
    before = std_key(std_session())

    assert (
        std_key(std_session(unused="edited")) == before,
        std_key(std_session(size="edited")) != before,
    ) == (True, True)
