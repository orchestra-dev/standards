import os
from enum import Enum
from itertools import pairwise
from json import dumps
from os import fsencode, getenv
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Callable, Iterable, Iterator

import pytest
from checks.base.schema import EMPTY_MAPPING
from checks.base.values import (
    Failed,
    Finding,
    Flaky,
    Passed,
    Reason,
    Skipped,
    Verdict,
)
from checks.languages.scanning import scanned
from checks.plan.declaration import (
    Command,
    Context,
    Finished,
    Invocation,
    MergedStreams,
)
from checks.plan.end_to_end import E2E_RUNS
from checks.plan.verdicts import NOT_STARTED
from checks.runtime.package import languages
from checks.runtime.process import SUBPROCESSES, run
from checks.runtime.units import (
    Checking,
    ExternalStandards,
    Growing,
    Opened,
    Shipped,
    keyed,
    opened,
    shipped_version,
)
from librarian.shell.interfaces.library import Keys
from standards_testkit import verdicts
from standards_testkit.helpers import PINS, STANDARDS, entry, ok
from standards_testkit.shells import CALLS, calls, context, faked, log
from standards_testkit.worktrees import repository, track, tracked, write
from std import runtime
from std.collections import (
    FrozenList,
    FrozenOrderedDict,
    FrozenOrderedSet,
    OrderedMapping,
    OrderedSequence,
)
from std.record import amend, field, record, stateful, to
from std.result import Err, raised, value
lazy from checks.base.pins import PinName
lazy from checks.plan.declaration import Check

from standards_rust.languages.rust import (
    CORE_TARGET,
    LANGUAGE,
    checks,
    cored,
    layers,
    lints,
    rule_scans,
)
from standards_rust.rules.config import BANS
from standards_rust.rules.layering import UNLISTED
from standards_rust.rules.rustdoc import FORMATS
from standards_rust.rules.unused_public import NO_CARGO
from standards_rust.rules.verdicts import (
    NO_LIBRARIES,
    UNDESCRIBED,
    libraries_of,
)


def uninstalled(program: str, install: str) -> Verdict:
    return Verdict(
        status=Skipped(
            reason=Reason(
                text=f"{program} not installed",
                fix=f"run {install}",
            ),
        ),
    )


def cargo_installed(program: str, pin: PinName) -> Verdict:
    install = f"cargo install --locked {program}@{PINS.version(pin)}"
    return uninstalled(program, install)


NO_NEXTEST: Final = cargo_installed("cargo-nextest", "NEXTEST")
TESTERS: Final = FrozenList("cargo-nextest", "cargo-mutants", "cargo-machete")
UNSTARTED: Final = "[Errno 2] No such file or directory: 'cargo'\n"
WOBBLY: Final = "core tests::wobbly"
LISTED_WOBBLY: Final = dumps(
    FrozenOrderedDict.of({
        "rust-suites": FrozenOrderedDict.of({
            "core": FrozenOrderedDict.of({
                "status": "listed",
                "testcases": FrozenOrderedDict.of({
                    "tests::wobbly": FrozenOrderedDict.of({
                        "filter-match": FrozenOrderedDict.of({
                            "status": "matches",
                        }),
                    }),
                }),
            }),
        }),
    }),
    default=dict,
)
NO_STD: Final = "#![no_std]\n"
ORDER: Final = (
    "exceptions",
    "rules",
    "workflows",
    "doc-links",
    "glossary",
    "markdown",
    "mode",
    "parts",
    "skills",
    "format",
    "lint",
    "core",
    "api",
    "test",
    "doctest",
    "mutation",
    "unused-dependencies",
    "unused-public",
    "duplication",
    "volume",
)


WATCHED: Final = (
    "RUSTC_WRAPPER",
    "CLIPPY_CONF_DIR",
    "PROPTEST_CASES",
    "PROPTEST_RNG_SEED",
    "PROPTEST_RNG_ALGORITHM",
    "PROPTEST_DISABLE_FAILURE_PERSISTENCE",
)
RUST: Final = PINS.RUST
TOOLCHAIN: Final = f"+{RUST}"
SHELL: Final = '[package.metadata.standards]\nlayer = "shell"\n'


def finished(
    invocation: Invocation,
    status: int,
    out: str = "",
    err: str = "",
) -> Finished:
    match invocation.streams:
        case MergedStreams():
            return Finished(status=status, stdout=(out + err).encode())
        case _:
            return Finished(
                status=status, stdout=out.encode(), stderr=err.encode()
            )


def junit_path(words: OrderedSequence[str]) -> Path:
    [config] = (
        word.removeprefix("standards:")
        for word in words
        if word.startswith("standards:")
    )
    return Path(config).with_name("test.junit.xml")


def named(given: Context, name: str) -> Check:
    return next(found for found in checks(given) if found.name == name)


def ran(given: Context, check: str, selected: Iterable[str] = ()) -> Verdict:
    return verdicts.ran(named(given, check), given=given, selected=selected)


@record
class Call:
    program: str
    words: FrozenList[str]
    wrapper: str
    clippy_config: str
    proptest: FrozenList[str]

    @property
    def runs_tests(self) -> bool:
        running = any(word in self.words for word in ("run", "test", "mutants"))
        return running and "--list" not in self.words


def recorded(line: str) -> Call:
    watched, argv = line.split("\x1f")
    program, *words = argv.split("\t")
    wrapper, config, *proptest = watched.split("\t")
    return Call(
        program=program,
        words=FrozenList.of(words),
        wrapper=wrapper,
        clippy_config=config,
        proptest=FrozenList.of(proptest),
    )


class CargoAvailability(Enum):
    RUNS = "runs"
    BROKEN = "broken"


@stateful
class Cargo:
    root: Path
    missing: FrozenList[str] = TESTERS
    environment: FrozenOrderedDict[str, str] = field(
        default_factory=FrozenOrderedDict,
    )
    availability: CargoAvailability = CargoAvailability.RUNS
    messages: str | None = None
    errors: str = ""
    clippy: int = 0
    members: FrozenList[str] = FrozenList("core", "app")
    rustdoc: int = 0
    undocumented: str = ""
    doctest: int = 0
    junit: str | None = None
    nextest_log: str = ""
    nextest: int = 0
    listed: str = LISTED_WOBBLY
    listing: int = 0
    mutants: str = "[]"
    outcomes: str | None = None
    mutation: int = 0
    machete: int = 0
    probed: str = ""
    probe: int = 0

    def context(self) -> Context:
        return context(
            self.root,
            logs=None,
            tools=faked(self.run, *self.missing),
            environment=FrozenOrderedDict.of({
                "XDG_CACHE_HOME": str(self.root.parent / "cache"),
                **self.environment,
            }),
        )

    def ran(self, check: str, selected: Iterable[str] = ()) -> Verdict:
        (self.root.parent / CALLS).unlink(missing_ok=True)
        return ran(self.context(), check, selected)

    def log(self, check: str) -> str:
        return log(self.context(), check=check)

    def run(self, invocation: Invocation) -> Finished:
        program, *words = invocation.argv
        if program in self.missing or (
            self.availability is CargoAvailability.BROKEN and program == "cargo"
        ):
            return finished(invocation, NOT_STARTED, err=UNSTARTED)
        kept = FrozenList.of(word for word in words if not word.startswith("+"))
        if program == "cargo" and kept == (
            "metadata",
            "--no-deps",
            "--format-version",
            "1",
        ):
            return finished(invocation, 0, self._metadata())
        with (self.root.parent / CALLS).open("a", encoding="utf-8") as record:
            watched = (invocation.env.get(name, "none") for name in WATCHED)
            argv = "\t".join(invocation.argv)
            _ = record.write("\t".join(watched) + f"\x1f{argv}\n")
        match program:
            case "uvx":
                return finished(invocation, self.probe, self.probed)
            case "cargo":
                return self.cargo(invocation, kept)
            case _:
                return Finished(status=0)

    def cargo(
        self,
        invocation: Invocation,
        words: OrderedSequence[str],
    ) -> Finished:
        match words:
            case ["clippy", *_]:
                return finished(
                    invocation,
                    self.clippy,
                    self.clippy_messages(),
                    self.errors,
                )
            case ["rustdoc", "-q", "--lib", "-p", library, *_]:
                failed = library == self.undocumented
                return Finished(status=1 if failed else self.rustdoc)
            case ["nextest", *_]:
                return self._nextest(invocation, words)
            case ["mutants", *_]:
                return self.mutated(words)
            case ["machete"]:
                return finished(invocation, self.machete, "unused: none\n")
            case _:
                return Finished(status=self.doctest)

    def _metadata(self) -> str:
        packages = FrozenList.of(
            FrozenOrderedDict.of({
                "name": member,
                "manifest_path": str(self.root / member / "Cargo.toml"),
                "dependencies": FrozenList(
                    FrozenOrderedDict.of({"path": str(self.root / "core")})
                )
                if member == "app"
                else FrozenList(),
            })
            for member in self.members
        )
        return dumps(
            FrozenOrderedDict.of({
                "workspace_root": str(self.root),
                "packages": packages,
            }),
            default=dict,
        )

    def clippy_messages(self) -> str:
        if self.messages is not None:
            return self.messages
        if self.clippy:
            return ""
        return "\n".join(artifact(self.root, name) for name in ("app", "core"))

    def _nextest(
        self,
        invocation: Invocation,
        words: OrderedSequence[str],
    ) -> Finished:
        _, mode, *_ = words
        if mode == "list":
            return finished(invocation, self.listing, self.listed)
        if self.junit is not None:
            _ = junit_path(words).write_text(self.junit, "utf-8")
        return finished(invocation, self.nextest, err=self.nextest_log)

    def mutated(self, words: OrderedSequence[str]) -> Finished:
        [output] = (
            path for flag, path in pairwise(words) if flag == "--output"
        )
        report = Path(output) / "mutants.out"
        report.mkdir(parents=True)
        _ = (report / "mutants.json").write_text(self.mutants, "utf-8")
        if self.outcomes is not None:
            _ = (report / "outcomes.json").write_text(self.outcomes, "utf-8")
        return Finished(status=self.mutation)

    def calls(self) -> Iterator[Call]:
        return (recorded(line) for line in calls(self.root))

    def called(self, program: str = "cargo") -> Iterator[str]:
        return (
            " ".join(call.words)
            for call in self.calls()
            if call.program == program
        )

    def environments(self) -> Iterator[str]:
        return (
            f"{call.wrapper} {call.clippy_config}"
            for call in self.calls()
            if call.program == "cargo"
        )

    def proptests(self) -> Iterator[FrozenList[str]]:
        return (
            call.proptest
            for call in self.calls()
            if call.program == "cargo" and call.runs_tests
        )

    def last_call(self) -> str:
        *_, call = self.called()
        return call


def real(project: Path) -> Context:
    return context(
        project,
        tools=SUBPROCESSES,
        environment=FrozenOrderedDict.of({
            "PATH": getenv("PATH", ""),
            "HOME": str(Path.home()),
            "XDG_CACHE_HOME": str(project.parent / "cache"),
            "CARGO_TERM_COLOR": "never",
        }),
    )


class WorkspaceShape(Enum):
    APP_AND_LIBRARY = "app_and_library"
    APP_ONLY = "app_only"


def manifests(
    root: Path,
    *,
    shape: WorkspaceShape = WorkspaceShape.APP_AND_LIBRARY,
    layered: str = "app",
) -> None:
    members = (
        '"core", "app"' if shape is WorkspaceShape.APP_AND_LIBRARY else '"app"'
    )
    write(
        root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": f"[workspace]\nmembers = [{members}]\n",
            "core/Cargo.toml": '[package]\nname = "core"\n'
            + (SHELL if layered == "core" else ""),
            "app/Cargo.toml": '[package]\nname = "app"\n'
            + (SHELL if layered == "app" else "")
            + '[dependencies]\ncore = { path = "../core" }\n',
        }),
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    work = repository(tmp_path)
    write(
        work,
        files=FrozenOrderedDict.of({
            "core/src/lib.rs": NO_STD,
            "app/src/main.rs": "fn main() {}\n",
        }),
    )
    manifests(work)
    return work


def cargo_check_versions(
    root: Path,
    *,
    project: Path,
) -> OrderedMapping[str, str]:
    library = raised(opened(project, root=root) > runtime.run(core_limit=1))
    assert isinstance(library, Opened)
    found = checks(context(project))
    return FrozenOrderedDict.of_pairs(
        (
            check.name,
            shipped_version(
                Checking(
                    check=check.name,
                    units=check.units,
                    checkers=FrozenList(),
                    version="1",
                    shipped=Shipped(
                        paths=FrozenList.of(
                            Path(path) for path in check.shipped
                        ),
                        home=project,
                        root=root,
                    ),
                ),
                keys=library.keys,
            ),
        )
        for check in found
        if check.name in {"format", "lint", "duplication"}
    )


@pytest.mark.parametrize(
    "config", FrozenList(".cargo/config.toml", "core/.cargo/config.toml")
)
def test_adding_and_removing_a_cargo_config_rekeys_the_cargo_checks(
    root: Path,
    config: str,
) -> None:
    tracked(root)
    project = root / "core"
    before = cargo_check_versions(root, project=project)
    write(root, files=FrozenOrderedDict((config, "[build]\njobs = 4\n")))
    tracked(root)
    configured = cargo_check_versions(root, project=project)
    assert configured.get("format") != before.get("format")
    assert configured.get("lint") != before.get("lint")
    assert configured.get("duplication") == before.get("duplication")

    (root / config).unlink()
    tracked(root)
    assert cargo_check_versions(root, project=project) == before


def test_a_sibling_cargo_config_does_not_rekey_the_part(root: Path) -> None:
    tracked(root)
    project = root / "core"
    before = cargo_check_versions(root, project=project)
    write(
        root,
        files=FrozenOrderedDict((
            "app/.cargo/config.toml",
            "[build]\njobs = 3\n",
        )),
    )
    tracked(root)
    assert cargo_check_versions(root, project=project) == before


def test_the_legacy_cargo_config_takes_precedence(root: Path) -> None:
    tracked(root)
    project = root / "core"
    modern = ".cargo/config.toml"
    write(root, files=FrozenOrderedDict((modern, "[build]\njobs = 4\n")))
    tracked(root)
    inherited = cargo_check_versions(root, project=project)

    write(
        root,
        files=FrozenOrderedDict((".cargo/config", "[build]\njobs = 5\n")),
    )
    tracked(root)
    preferred = cargo_check_versions(root, project=project)
    assert preferred.get("lint") != inherited.get("lint")

    (root / modern).unlink()
    tracked(root)
    assert cargo_check_versions(root, project=project) == preferred


@pytest.fixture
def cargo(root: Path) -> Cargo:
    return Cargo(root=root)


def message(
    root: Path,
    text: str,
    *,
    code: str | None = "clippy::unwrap_used",
    file: str | None = "app/src/main.rs",
    level: str = "error",
) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-message",
            "target": FrozenOrderedDict.of({
                "src_path": f"{root}/app/src/main.rs",
            }),
            "message": FrozenOrderedDict.of({
                "level": level,
                "message": text,
                "code": FrozenOrderedDict.of({"code": code}) if code else None,
                "spans": FrozenList(
                    FrozenOrderedDict.of({
                        "file_name": file,
                        "line_start": 3,
                        "is_primary": True,
                    })
                )
                if file
                else FrozenList(),
                "rendered": f"{level}: {text}\n  --> {file}:3:5\n\n"
                if file
                else f"{level}: {text}\n\n",
            }),
        }),
        default=dict,
    )


def artifact(root: Path, name: str) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "reason": "compiler-artifact",
            "manifest_path": f"{root}/{name}/Cargo.toml",
        }),
        default=dict,
    )


def test_the_rust_language_is_declared() -> None:
    loaded = languages().get("rust")
    assert loaded is not None
    assert ok(loaded()) is LANGUAGE
    assert LANGUAGE.language == "rust"
    assert LANGUAGE.unready("home", pins=PINS) is None


def test_the_language_declares_its_checks_in_order(cargo: Cargo) -> None:
    given = cargo.context()
    declared = checks(given)
    assert FrozenList.of(found.name for found in declared) == ORDER
    assert libraries_of(layers(given)) == ("core",)
    assert not any(
        found.tools for found in declared if found.name in ORDER[8:12]
    )
    assert named(given, "rules").tools == ("AST_GREP",)
    assert named(given, "mutation").tools == ("CARGO_MUTANTS",)
    assert named(given, "unused-dependencies").tools == ("CARGO_MACHETE",)
    assert named(given, "volume").tools == ("SCC",)


def test_core_and_api_report_the_libraries_they_cannot_check(
    cargo: Cargo,
) -> None:
    root = cargo.root
    manifests(root, shape=WorkspaceShape.APP_ONLY)
    assert cargo.ran("core") == NO_LIBRARIES
    assert cargo.ran("api") == NO_LIBRARIES
    (root / "Cargo.toml").unlink()
    assert cargo.ran("core") == Verdict(
        status=Failed(reason=Reason(text=UNLISTED)),
    )
    assert cargo.ran("api") == UNDESCRIBED
    manifests(root, layered="core")
    core = cargo.ran("core")
    assert isinstance(core.status, Failed)
    assert core.status.reason is not None
    assert (
        "app/Cargo.toml: has binaries but no no_std library"
        in core.status.reason.text
    )
    assert cargo.ran("api") == UNDESCRIBED
    write(root, files=FrozenOrderedDict.of({"Cargo.toml": "not toml ["}))
    unparsed = cargo.ran("core")
    assert isinstance(unparsed.status, Failed)
    assert unparsed.status.reason is not None
    assert unparsed.status.reason.text.startswith("core-libraries: ")


def test_the_toolchain_is_the_rust_pin_unless_the_project_keeps_its_own(
    cargo: Cargo,
) -> None:
    given = cargo.context()
    assert LANGUAGE.toolchain(given) == f"RUST={RUST}"
    write(cargo.root, files=FrozenOrderedDict.of({"rust-toolchain.toml": ""}))
    assert not LANGUAGE.toolchain(given)
    assert not FrozenList.of(cargo.calls())


def test_the_packages_are_the_workspace_members_cargo_lists(root: Path) -> None:
    given = context(root)
    assert FrozenList.of(LANGUAGE.packages(given)) == ("core", "app")
    write(root, files=FrozenOrderedDict.of({"Cargo.toml": "not toml ["}))
    assert not FrozenList.of(LANGUAGE.packages(given))


def test_format_runs_cargo_fmt_with_the_standard_config_unless_one_is_kept(
    root: Path,
) -> None:
    given = context(root)
    config = (
        STANDARDS / "packages/rust/src/standards_rust/config/rustfmt.toml"
    ).as_posix()
    assert named(given, "format").run == Command(
        argv=FrozenList(
            "cargo", TOOLCHAIN, "fmt", "--check", "--", "--config-path", config
        ),
    )
    write(
        root,
        files=FrozenOrderedDict.of({".rustfmt.toml": "", "rust-toolchain": ""}),
    )
    assert named(given, "format").run == Command(
        argv=FrozenList("cargo", "fmt", "--check"),
    )


def test_the_format_fix_runs_cargo_fmt_as_the_check_without_check(
    root: Path,
) -> None:
    found = named(context(root), "format")
    assert isinstance(found.run, Command)
    checked = found.run.argv
    assert found.fix == Command(
        argv=FrozenList.of(flag for flag in checked if flag != "--check"),
    )


def test_lints_come_from_the_fragment_unless_the_manifest_declares_them(
    root: Path,
) -> None:
    given = context(root)
    found = ok(lints(given))
    assert found[:10] == (
        "-D",
        "warnings",
        "-D",
        "unsafe_code",
        "-D",
        "unreachable_pub",
        "-D",
        "unused_results",
        "-D",
        "clippy::all",
    )
    assert found[-4:] == (
        "-A",
        "clippy::missing_panics_doc",
        "-A",
        "clippy::must_use_candidate",
    )
    assert len(found) % 2 == 0
    write(
        root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": "[workspace.lints.clippy]\nall = 'deny'\n",
        }),
    )
    advice = ("-A", "clippy::option_if_let_else", "-A", "clippy::map_unwrap_or")
    assert ok(lints(given)) == (*BANS, *advice)
    write(
        root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": "[lints]\nworkspace = true\n"
        }),
    )
    assert ok(lints(given)) == (*BANS, *advice)
    write(root, files=FrozenOrderedDict.of({"Cargo.toml": "not toml ["}))
    assert isinstance(lints(given), Err)


def test_lint_reports_clippy_findings_from_its_json_messages(
    cargo: Cargo,
) -> None:
    root = cargo.root
    unwrapped = message(root, "used `unwrap()`")
    linted = amend(
        cargo,
        to(
            Cargo,
            messages="\n".join((
                artifact(root, "core"),
                unwrapped,
                unwrapped,
                message(root, "aborting due to 1 previous error", file=None),
                message(root, "unused", code=None, level="warning"),
                message(root, "noted", level="note"),
                '{"reason":"build-finished","success":false}',
            )),
            errors="error: could not compile `app` (bin) due to 1 error\n",
            clippy=101,
        ),
    )
    assert linted.ran("lint", ("core", "app")) == Verdict(
        status=Failed(),
        findings=FrozenList(
            Finding(
                rule="clippy::unwrap_used",
                message="used `unwrap()`",
                path=PurePosixPath("app/src/main.rs"),
                line=3,
            ),
            Finding(
                rule="rustc",
                message="unused",
                path=PurePosixPath("app/src/main.rs"),
                line=3,
            ),
        ),
        passed=FrozenOrderedSet("core"),
    )
    written = linted.log("lint")
    assert (
        written.count("error: used `unwrap()`\n  --> app/src/main.rs:3:5") == 1
    )
    assert "could not compile `app`" in written
    [call] = linted.called()
    clippy = (
        f"{TOOLCHAIN} clippy --keep-going --all-targets --workspace --no-deps"
        " --message-format=json -- -D warnings"
    )
    assert call.startswith(clippy)
    [invocation] = linted.calls()
    assert invocation.wrapper == "sccache"
    folder = Path(invocation.clippy_config)
    config = (folder / "clippy.toml").read_text(encoding="utf-8")
    assert "disallowed-types" in config
    assert "alloc::rc::Rc" not in config


def test_a_clippy_error_does_not_pass_an_unreached_crate(cargo: Cargo) -> None:
    track(cargo.root / "app/src/main.rs")
    track(cargo.root / "core/src/lib.rs")
    failing = message(cargo.root, "used `unwrap()`")
    verdict = amend(cargo, to(Cargo, messages=failing, clippy=101)).ran(
        "lint",
        ("core", "app"),
    )

    assert isinstance(verdict.status, Failed)
    assert FrozenList.of(verdict.unrun) == ("core/src/lib.rs",)
    assert FrozenList.of(finding.path for finding in verdict.findings) == (
        PurePosixPath("app/src/main.rs"),
    )


@pytest.mark.parametrize("status", FrozenList(-9, 101))
def test_lint_reports_an_incomplete_cargo_execution(
    cargo: Cargo,
    status: int,
) -> None:
    partial = message(cargo.root, "used `unwrap()`") if status < 0 else ""
    verdict = amend(cargo, to(Cargo, clippy=status, messages=partial)).ran(
        "lint"
    )
    assert isinstance(verdict.status, Failed)
    assert verdict.status.reason == Reason(
        text=f"cargo clippy did not complete (status {status}); see lint.log",
    )
    assert FrozenList.of(found.rule for found in verdict.findings) == (
        ("clippy::unwrap_used",) if partial else ()
    )


def test_a_successful_clippy_run_only_passes_crates_with_artifacts(
    cargo: Cargo,
) -> None:
    only_core = amend(cargo, to(Cargo, messages=artifact(cargo.root, "core")))
    verdict = only_core.ran("lint", ("core", "app"))

    assert isinstance(verdict.status, Passed)
    assert FrozenList.of(verdict.unrun) == ("app/src/main.rs",)


def lint_config_key(cargo: Cargo, *, keys: Keys) -> str:
    declaration = named(cargo.context(), "lint")
    checking = Checking(
        check="rust lint",
        units=declaration.units,
        checkers=declaration.checkers,
        version="",
        shipped=Shipped(
            paths=FrozenList.of(map(Path, declaration.shipped)),
            home=STANDARDS,
            root=cargo.root,
        ),
    )
    return shipped_version(checking, keys=keys)


def test_lint_rekeys_when_the_loaded_project_config_changes(
    cargo: Cargo,
) -> None:
    config = cargo.root / "clippy.toml"
    keys = raised(
        Keys.at(cargo.root, environment=cargo.context().environment)
        > runtime.run(core_limit=1)
    )
    assert isinstance(keys, Keys)
    without = lint_config_key(cargo, keys=keys)
    _ = config.write_text('msrv = "1.80"\n', encoding="utf-8")
    before = lint_config_key(cargo, keys=keys)
    _ = config.write_text('msrv = "1.81"\n', encoding="utf-8")
    after = lint_config_key(cargo, keys=keys)

    assert without != before
    assert before != after


def rust_source(path: PurePosixPath) -> bool:
    return path.suffix == ".rs"


def rust_source_selector(_: Checking) -> Callable[[PurePosixPath], bool]:
    return rust_source


def no_projection(_: str) -> None:
    return None


def clippy_unit_keys(given: Context, check: str) -> OrderedMapping[str, str]:
    library = raised(
        opened(given.project, root=given.project) > runtime.run(core_limit=1)
    )
    assert isinstance(library, Opened)
    declaration = named(given, check)
    checking = Checking(
        check=check,
        units=declaration.units,
        checkers=declaration.checkers,
        version="",
        standards_source=ExternalStandards(),
    )
    growing = Growing(
        keys=library.keys,
        part=library.part,
        root=given.project,
        otherwise=rust_source_selector,
        by=no_projection,
    )
    found = raised(
        keyed((checking,), growing=growing) > runtime.run(core_limit=1)
    )
    return FrozenOrderedDict.of_pairs(
        (unit.scope, unit.fingerprint)
        for unit in found.plan.checks.get(check, ())
    )


@pytest.mark.parametrize("check", FrozenList("lint", "core"))
def test_nested_clippy_edits_rekey_only_the_owning_package(
    cargo: Cargo,
    check: str,
) -> None:
    project = cargo.root
    tracked(project)
    given = cargo.context()
    before = clippy_unit_keys(given, check)
    added = project / "app/.clippy.toml"
    _ = added.write_text('msrv = "1.80"\n', encoding="utf-8")
    track(added)
    configured = clippy_unit_keys(given, check)
    _ = added.write_text('msrv = "1.81"\n', encoding="utf-8")
    edited = clippy_unit_keys(given, check)
    assert edited.get("app/src/main.rs") != configured.get("app/src/main.rs")
    assert configured.get("app/src/main.rs") != before.get("app/src/main.rs")
    assert before.get("core/src/lib.rs") is not None
    assert (
        edited.get("core/src/lib.rs")
        == configured.get("core/src/lib.rs")
        == before.get("core/src/lib.rs")
    )


def test_lint_names_no_path_for_a_finding_outside_the_project(
    cargo: Cargo,
) -> None:
    root = cargo.root
    missing = "package `app` is missing `package.description` metadata"
    outside = (cargo.context().logs / "lint/clippy.toml").as_posix()
    reported = amend(
        cargo,
        to(
            Cargo,
            messages="\n".join((
                message(
                    root,
                    missing,
                    code="clippy::cargo_common_metadata",
                    file=outside,
                ),
                message(root, "beside", file="../other/src/lib.rs"),
            )),
            clippy=101,
        ),
    )
    assert reported.ran("lint", ("app",)).findings == (
        Finding(rule="clippy::cargo_common_metadata", message=missing),
        Finding(rule="clippy::unwrap_used", message="beside"),
    )


def test_lint_builds_incrementally_without_sccache(cargo: Cargo) -> None:
    environment = FrozenOrderedDict.of({"CARGO_INCREMENTAL": "1"})
    incremental = amend(cargo, to(Cargo, environment=environment))
    assert incremental.ran("lint", ("core",)) == Verdict(status=Passed())
    [recorded] = incremental.environments()
    assert recorded.startswith("none ")
    assert not FrozenList.of(incremental.called("sccache"))


def test_lint_passes_with_the_wrapper_the_caller_set(cargo: Cargo) -> None:
    environment = FrozenOrderedDict.of({"RUSTC_WRAPPER": "other"})
    wrapped = amend(cargo, to(Cargo, environment=environment))
    assert wrapped.ran("lint", ("core",)) == Verdict(status=Passed())
    [recorded] = wrapped.environments()
    assert recorded.startswith("other ")
    assert not FrozenList.of(wrapped.called("sccache"))
    noise = amend(
        wrapped, to(Cargo, messages=f"{wrapped.clippy_messages()}\n{{not json")
    )
    assert noise.ran("lint") == Verdict(status=Passed())
    garbled = amend(
        wrapped, to(Cargo, messages='{"reason": "compiler-message"}')
    )
    verdict = garbled.ran("lint")
    assert isinstance(verdict.status, Failed)
    assert wrapped.log("lint").startswith("lint: ")


def test_sccache_startup_does_not_inherit_the_run_temp(cargo: Cargo) -> None:
    given = amend(
        cargo.context(),
        to(
            Context,
            environment=FrozenOrderedDict.of({
                **cargo.context().environment,
                "TMPDIR": str(cargo.root / "run-scratch"),
                "SCCACHE_SERVER_UDS": str(cargo.root / "private.sock"),
            }),
        ),
    )
    startup = cargo.root.parent / "sccache-tmp"

    def launch(invocation: Invocation) -> Finished:
        if invocation.argv == ("sccache", "--start-server"):
            _ = startup.write_text(
                invocation.env.get("TMPDIR", ""), encoding="utf-8"
            )
        return cargo.run(invocation)

    configured = amend(given, to(Context, tools=faked(launch, *cargo.missing)))
    assert ran(configured, "lint").status == Passed()
    assert startup.read_text(encoding="utf-8") != given.environment.get(
        "TMPDIR"
    )


@pytest.mark.skipif(
    os.name == "nt", reason="sccache uses named pipes on Windows"
)
def test_sccache_starts_with_a_short_socket_path_from_a_deep_cache(
    cargo: Cargo,
) -> None:
    standard = cargo.context()
    cache = cargo.root / ("nested-" * 16)
    given = amend(
        standard,
        to(
            Context,
            environment=standard.environment
            | FrozenOrderedDict.of({
                "XDG_CACHE_HOME": str(cache),
                "SCCACHE_SERVER_UDS": "test.sock",
            }),
        ),
    )

    def launch(invocation: Invocation) -> Finished:
        if invocation.argv == ("sccache", "--start-server"):
            scratch = invocation.env.get("TMPDIR")
            assert scratch is not None
            startup_socket = Path(scratch) / "sccacheABCDEF" / "sock"
            assert len(fsencode(startup_socket)) < 104
        return cargo.run(invocation)

    configured = amend(given, to(Context, tools=faked(launch, *cargo.missing)))
    assert ran(configured, "lint").status == Passed()
    assert "--start-server" in FrozenList.of(cargo.called("sccache"))


def test_lint_runs_cargo_without_sccache_and_skips_without_cargo(
    cargo: Cargo,
) -> None:
    unwrapped = amend(
        cargo, to(Cargo, missing=FrozenList(*TESTERS, "sccache"), clippy=101)
    )
    assert isinstance(unwrapped.ran("lint", ("core",)).status, Failed)
    [environment] = unwrapped.environments()
    assert environment.startswith("none ")
    assert (
        amend(cargo, to(Cargo, missing=FrozenList("cargo"))).ran("lint")
        == NO_CARGO
    )


def test_lint_uses_the_clippy_config_the_project_keeps(cargo: Cargo) -> None:
    write(
        cargo.root,
        files=FrozenOrderedDict.of({"clippy.toml": 'msrv = "1.80"\n'}),
    )
    assert cargo.ran("lint") == Verdict(status=Passed())
    [invocation] = cargo.calls()
    config = Path(invocation.clippy_config) / "clippy.toml"
    assert 'msrv = "1.80"' in config.read_text(encoding="utf-8")
    write(cargo.root, files=FrozenOrderedDict.of({"clippy.toml": "not toml ["}))
    verdict = cargo.ran("lint")
    assert isinstance(verdict.status, Failed)
    assert cargo.log("lint").startswith("lint: ")
    _ = (cargo.root / "clippy.toml").write_bytes(b"msrv = \xff")
    corrupt = cargo.ran("lint")
    assert isinstance(corrupt.status, Failed)
    assert "clippy.toml is not UTF-8" in cargo.log("lint")
    assert "at byte 7" in cargo.log("lint")


def test_core_builds_the_libraries_for_the_no_std_target(cargo: Cargo) -> None:
    assert cargo.ran("core", ("core",)) == Verdict(status=Passed())
    assert cargo.last_call() == (
        f"{TOOLCHAIN} clippy --keep-going --lib --target {CORE_TARGET}"
        " --all-features -p core --no-deps --message-format=json -- --cap-lints warn"
    )
    *_, invocation = cargo.calls()
    assert invocation.wrapper == "sccache"
    folder = Path(invocation.clippy_config)
    assert "alloc::rc::Rc" in (folder / "clippy.toml").read_text("utf-8")
    assert cargo.log("core").endswith("no_std: core\n")
    write(
        cargo.root,
        files=FrozenOrderedDict.of({"core/src/lib.rs": "pub fn f() {}\n"}),
    )
    verdict = cargo.ran("core", ("core",))
    assert isinstance(verdict.status, Failed)
    assert not verdict.passed
    assert "doesn't declare `#![no_std]`" in cargo.log("core")


def test_core_reads_every_file_of_the_libraries(cargo: Cargo) -> None:
    write(
        cargo.root,
        files=FrozenOrderedDict.of({
            "core/src/extra.rs": "extern crate std;\n"
        }),
    )
    assert isinstance(cargo.ran("core", ("core",)).status, Failed)
    assert "core/src/extra.rs:1: `extern crate std`" in cargo.log("core")


def test_core_reports_a_stale_exception_only_when_the_build_completed(
    cargo: Cargo,
) -> None:
    write(
        cargo.root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("core/**/*.rs", rule="box"),
        }),
    )
    track(cargo.root / "exceptions.toml")
    stale = "exceptions.toml (core/**/*.rs, box)"
    assert isinstance(cargo.ran("core", ("core",)).status, Failed)
    assert stale in cargo.log("core")
    built = artifact(cargo.root, "core")
    built_cargo = amend(cargo, to(Cargo, clippy=101, messages=built))
    (built_cargo.context().logs / "core.log").unlink()
    assert isinstance(built_cargo.ran("core", ("core",)).status, Failed)
    assert stale not in built_cargo.log("core")


def test_core_names_the_target_to_install(cargo: Cargo) -> None:
    untargeted = amend(
        cargo,
        to(
            Cargo,
            clippy=101,
            errors=f"note: the `{CORE_TARGET}` target may not be installed\n",
        ),
    )
    fix = f"rustup target add {CORE_TARGET}"
    assert untargeted.ran("core", ("core",)) == Verdict(
        status=Failed(
            reason=Reason(
                text=f"the {CORE_TARGET} target may not be installed",
                fix=fix,
            ),
        ),
    )
    assert untargeted.log("core").endswith(f"{fix}\n")
    assert (
        amend(untargeted, to(Cargo, missing=FrozenList("cargo"))).ran("core")
        == NO_CARGO
    )


def test_core_credits_the_libraries_that_built(cargo: Cargo) -> None:
    write(
        cargo.root, files=FrozenOrderedDict.of({".clippy.toml": "not toml ["})
    )
    verdict = cargo.ran("core", ("core",))
    assert isinstance(verdict.status, Failed)
    assert cargo.log("core").startswith("core: ")
    (cargo.root / ".clippy.toml").unlink()
    compiled = amend(
        cargo,
        to(
            Cargo,
            clippy=101,
            messages="\n".join((
                artifact(cargo.root, "core"),
                '{"reason":"build-finished","success":false}',
            )),
            errors="error: could not compile `app` (bin)\n",
        ),
    )
    both = FrozenList("core", "app")
    assert value(
        cored(compiled.context(), libraries=both, selected=both) > runtime.run
    ) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet("core"),
        unrun=FrozenOrderedDict.of({
            "app/src/main.rs": Reason(text="Clippy could not verify this crate")
        }),
    )


def documented(project: Path, version: int) -> None:
    write(
        project,
        files=FrozenOrderedDict.of({
            "target/doc/core.json": dumps(
                FrozenOrderedDict.of({
                    "format_version": version,
                    "index": EMPTY_MAPPING,
                    "paths": EMPTY_MAPPING,
                }),
                default=dict,
            ),
        }),
    )


def test_api_documents_each_library_as_rustdoc_json(cargo: Cargo) -> None:
    [version] = FORMATS
    documented(cargo.root, version)
    assert cargo.ran("api", ("core",)) == Verdict(status=Passed())
    assert cargo.last_call() == (
        f"{TOOLCHAIN} rustdoc -q --lib -p core -- -Zunstable-options"
        " --output-format json --document-hidden-items"
    )
    *_, environment = cargo.environments()
    assert environment == "sccache none"
    documented(cargo.root, 0)
    verdict = cargo.ran("api", ("core",))
    assert isinstance(verdict.status, Failed)
    assert "rustdoc JSON format 0 is untested" in cargo.log("api")
    failing = amend(cargo, to(Cargo, rustdoc=1))
    assert failing.ran("api", ("core",)) == Verdict(status=Failed())
    assert cargo.log("api").endswith("error: could not document `core`\n")
    assert (
        amend(cargo, to(Cargo, missing=FrozenList("cargo"))).ran("api")
        == NO_CARGO
    )


def test_api_fails_when_a_library_cannot_be_documented(cargo: Cargo) -> None:
    [version] = FORMATS
    documented(cargo.root, version)
    write(
        cargo.root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": '[workspace]\nmembers = ["core", "base", "app"]\n',
            "base/Cargo.toml": '[package]\nname = "base"\n',
            "base/src/lib.rs": NO_STD,
        }),
    )
    undocumented = amend(cargo, to(Cargo, undocumented="base"))
    found = layers(undocumented.context())
    assert libraries_of(found) == ("core", "base")
    assert undocumented.ran("api", ("core", "base")) == Verdict(
        status=Failed(),
        passed=FrozenOrderedSet("core"),
    )
    assert undocumented.log("api").count("could not document") == 1


def installed() -> bool:
    listed = run("rustup", "target", "list", "--toolchain", RUST, "--installed")
    return CORE_TARGET in listed.stdout.splitlines()


@pytest.mark.skipif(
    not installed(),
    reason=f"nightly with {CORE_TARGET} isn't installed",
)
def test_core_and_api_check_a_real_workspace(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": (
                '[workspace]\nmembers = ["core", "app"]\nresolver = "3"\n'
            ),
            "core/Cargo.toml": (
                '[package]\nname = "kernel"\nversion = "0.1.0"\nedition = "2024"\n'
            ),
            "core/src/lib.rs": f"{NO_STD}pub const fn one() -> u8 {{ 1 }}\n",
            "app/Cargo.toml": (
                '[package]\nname = "app"\nversion = "0.1.0"\n'
                'edition = "2024"\n[package.metadata.standards]\n'
                'layer = "shell"\n[dependencies]\n'
                'kernel = { path = "../core" }\n'
            ),
            ".gitignore": "target\n",
        }),
    )
    given = real(root)
    assert libraries_of(layers(given)) == ("kernel",)
    assert ran(given, "core", ("kernel",)) == Verdict(status=Passed())
    assert ran(given, "api", ("kernel",)) == Verdict(status=Passed())
    write(
        root,
        files=FrozenOrderedDict.of({
            "core/src/lib.rs": "extern crate std;\npub fn f() {}\n",
        }),
    )
    verdict = ran(real(root), "core", ("kernel",))
    assert isinstance(verdict.status, Failed)
    assert "doesn't declare `#![no_std]`" in log(given, check="core")


def checks_of(given: Context) -> OrderedSequence[str]:
    return FrozenList.of(found.name for found in checks(given))


def last_line(cargo: Cargo, check: str) -> str:
    *_, line = cargo.log(check).splitlines()
    return line


def configs(cargo: Cargo) -> FrozenList[str]:
    config = cargo.context().logs / "nextest.toml"
    return FrozenList.of(config.read_text(encoding="utf-8").splitlines())


def case(name: str, outcome: str = "", message: str = "") -> str:
    if not outcome:
        return f'<testcase name="{name}"/>'
    return (
        f'<testcase name="{name}"><{outcome} message="{message}">'
        f"trace</{outcome}><system-out>out</system-out></testcase>"
    )


def junit(**suites: Iterable[str]) -> str:
    return "".join((
        '<?xml version="1.0" encoding="UTF-8"?><testsuites>',
        *(
            "".join((
                f'<testsuite name="{name.replace("_", "::bin/")}">',
                *cases,
                "</testsuite>",
            ))
            for name, cases in suites.items()
        ),
        "</testsuites>",
    ))


@pytest.fixture
def nextest(cargo: Cargo) -> Cargo:
    return amend(cargo, to(Cargo, missing=TESTERS[1:]))


def run_call(given: Context, *extra: str) -> str:
    return " ".join((
        f"{TOOLCHAIN} nextest run --workspace",
        *extra,
        "--no-fail-fast --no-tests=warn --hide-progress-bar --status-level pass",
        f"--tool-config-file standards:{given.logs / 'nextest.toml'}",
        "--final-status-level flaky --run-ignored all --test-threads 1",
    ))


def test_the_test_checks_run_nextest_and_skip_without_it(cargo: Cargo) -> None:
    given = cargo.context()
    assert named(given, "test").tools == ("NEXTEST",)
    assert "doctest" in checks_of(given)
    assert cargo.ran("test", ("core", "app")) == NO_NEXTEST
    assert not FrozenList.of(cargo.called())
    unfound = amend(cargo, to(Cargo, missing=FrozenList("cargo")))
    assert unfound.ran("test", ("core",)) == NO_CARGO


def test_nextest_pins_its_version_and_doctest_needs_a_library(
    nextest: Cargo,
) -> None:
    given = nextest.context()
    assert named(given, "test").tools == ("NEXTEST",)
    assert checks_of(given)[13:16] == ("test", "doctest", "mutation")
    root = nextest.root
    _ = (root / "core/src/lib.rs").rename(root / "core/lib.rs")
    write(root, files=FrozenOrderedDict.of({"target/debug/src/lib.rs": NO_STD}))
    assert "doctest" not in checks_of(given)
    write(root, files=FrozenOrderedDict.of({"core/src/inner/lib.rs": NO_STD}))
    assert "doctest" in checks_of(given)


def test_doctest_runs_the_documentation_tests_with_the_release_cases(
    nextest: Cargo,
) -> None:
    assert nextest.ran("doctest") == Verdict(status=Passed())
    assert (
        nextest.last_call()
        == f"{TOOLCHAIN} test --doc --quiet -- --test-threads=1"
    )
    assert FrozenList.of(nextest.proptests()) == (("1024", "1", "cc", "1"),)
    assert amend(nextest, to(Cargo, doctest=101)).ran("doctest") == Verdict(
        status=Failed(),
    )
    assert (
        amend(nextest, to(Cargo, missing=FrozenList("cargo"))).ran("doctest")
        == NO_CARGO
    )


def test_nextest_runs_the_selected_packages_with_the_standard_config(
    nextest: Cargo,
) -> None:
    given = nextest.context()
    passing = amend(
        nextest, to(Cargo, junit=junit(core=(case("tests::good"),)))
    )
    assert passing.ran("test", ("core", "app")) == Verdict(status=Passed())
    expression = "-E package(=core) | package(=app)"
    assert passing.last_call() == run_call(given, expression)
    assert FrozenList.of(passing.proptests()) == (("1024", "1", "cc", "1"),)
    report = (given.logs / "test.junit.xml").as_posix()
    assert configs(passing) == ("[profile.default.junit]", f'path = "{report}"')
    assert passing.ran("test") == Verdict(status=Passed())
    assert passing.last_call() == run_call(given)
    unfound = amend(passing, to(Cargo, missing=FrozenList("cargo")))
    assert unfound.ran("test", ("core",)) == NO_CARGO


def test_nextest_findings_come_from_its_junit_report(nextest: Cargo) -> None:
    failing = amend(
        nextest,
        to(
            Cargo,
            nextest=100,
            junit=junit(
                core=(case("tests::good"),),
                app_app=(
                    case(
                        "tests::bad", "failure", "panicked at app/src/main.rs:3"
                    ),
                    case("tests::hung", "error", "timed out"),
                    (
                        '<testcase name="tests::slow"><failure type="test timeout"/>'
                        '<rerunFailure type="test timeout"/></testcase>'
                    ),
                ),
            ),
        ),
    )
    assert failing.ran("test", ("core", "app")) == Verdict(
        status=Failed(),
        findings=FrozenList(
            Finding(
                rule="nextest:failure",
                message="app::bin/app tests::bad: panicked at app/src/main.rs:3",
            ),
            Finding(
                rule="nextest:error",
                message="app::bin/app tests::hung: timed out",
            ),
            Finding(
                rule="nextest:failure",
                message="app::bin/app tests::slow: test timeout",
            ),
        ),
        passed=FrozenOrderedSet("core"),
    )
    other = junit(
        core=(case("tests::good"),),
        other=(case("t", "failure", "no"),),
    )
    assert (
        not amend(failing, to(Cargo, junit=other))
        .ran("test", ("core", "app"))
        .passed
    )
    reportless = amend(failing, to(Cargo, junit=None))
    assert reportless.ran("test", ("core",)) == Verdict(status=Failed())
    good = amend(failing, to(Cargo, junit=junit(core=(case("tests::good"),))))
    assert good.ran("test", ("core", "app")) == Verdict(status=Failed())
    assert reportless.ran("test", ("core",)) == Verdict(status=Failed())
    broken = amend(failing, to(Cargo, nextest=0, junit="<testsuites>"))
    assert isinstance(broken.ran("test", ("core",)).status, Failed)
    assert last_line(failing, "test").startswith("test: ")


def test_a_test_listed_flaky_that_passes_on_retry_is_flaky(
    nextest: Cargo,
) -> None:
    write(
        nextest.root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("*wobbly", rule="flaky"),
        }),
    )
    track(nextest.root / "exceptions.toml")
    given = nextest.context()
    retried = f"   FLAKY 2/2 [   0.005s] {WOBBLY}\n"
    retrying = amend(
        nextest,
        to(
            Cargo,
            junit=junit(
                core=(case("tests::wobbly", "flakyFailure", "first try"),)
            ),
            nextest_log=retried,
        ),
    )
    assert retrying.ran("test", ("core",)) == Verdict(
        status=Flaky(),
        findings=FrozenList(
            Finding(rule="nextest:flaky", message=f"{WOBBLY}: first try")
        ),
    )
    assert configs(retrying) == (
        "[[profile.default.overrides]]",
        'filter = "test(#*wobbly)"',
        "retries = 1",
        "[profile.default.junit]",
        f'path = "{(given.logs / "test.junit.xml").as_posix()}"',
    )
    assert retrying.last_call() == (
        f"{TOOLCHAIN} nextest list --workspace --run-ignored all"
        " --ignore-default-filter --tool-config-file"
        f" standards:{given.logs / 'nextest.toml'}"
        " --message-format json -E test(#*wobbly)"
    )
    assert (given.logs / "flaky-0.json").read_text(encoding="utf-8") == (
        LISTED_WOBBLY
    )
    crashed = junit(core=(case("tests::wobbly", "flakyError", "crashed"),))
    (given.logs / "test.log").unlink()
    quiet = amend(retrying, to(Cargo, junit=crashed, nextest_log=""))
    assert isinstance(quiet.ran("test", ("core",)).status, Flaky)
    assert isinstance(
        amend(retrying, to(Cargo, junit=None)).ran("test", ("core",)).status,
        Failed,
    )


def test_a_flaky_exception_no_test_needed_fails_the_tests(
    nextest: Cargo,
) -> None:
    write(
        nextest.root,
        files=FrozenOrderedDict.of({
            "exceptions.toml": entry("*wobbly", rule="flaky"),
        }),
    )
    track(nextest.root / "exceptions.toml")
    stale_listed = amend(
        nextest,
        to(
            Cargo,
            junit=junit(
                core=(
                    case("tests::wobbly"),
                    case("tests::other", "flakyFailure", "first try"),
                ),
            ),
            nextest_log=f"        PASS [   0.005s] {WOBBLY}\n",
        ),
    )
    stale = stale_listed.ran("test", ("core",))
    assert isinstance(stale.status, Failed)
    assert stale.findings[:1] == (
        Finding(rule="nextest:flaky", message="core tests::other: first try"),
    )
    wobbly = amend(
        stale_listed, to(Cargo, junit=junit(core=(case("tests::wobbly"),)))
    )
    assert not stale.passed
    assert "Found 1 issues" in wobbly.log("test")
    assert amend(wobbly, to(Cargo, listing=101)).ran(
        "test", ("core",)
    ) == Verdict(
        status=Failed(),
    )
    _ = amend(wobbly, to(Cargo, nextest=100)).ran("test", ("core",))
    assert "nextest list" not in wobbly.last_call()
    _ = (wobbly.root / "exceptions.toml").write_bytes(b"\xff")
    unreadable = wobbly.ran("test", ("core",))
    assert unreadable == Verdict(
        status=Failed(
            reason=Reason(
                text="exceptions.toml is not UTF-8: invalid start byte at byte 0"
            )
        ),
    )


MISSED_FILE: Final = "app/src/main.rs"
MISSED_NAME: Final = "replace main with ()"


def missed() -> FrozenOrderedDict[str, object]:
    return FrozenOrderedDict.of({
        "file": MISSED_FILE,
        "name": MISSED_NAME,
        "package": "app",
        "function": FrozenOrderedDict.of({"function_name": "main"}),
    })


@pytest.fixture
def release(cargo: Cargo) -> Cargo:
    return amend(cargo, to(Cargo, missing=FrozenList()))


def mutants_call(cargo: Cargo) -> tuple[str, str]:
    call = next(found for found in cargo.called() if "mutants" in found)
    options, output = call.split(" --output ")
    return options, output


def outcomes(summary: str) -> str:
    return dumps(
        FrozenOrderedDict.of({
            "outcomes": FrozenList(
                FrozenOrderedDict.of({
                    "scenario": "Baseline",
                    "summary": "Success",
                }),
                FrozenOrderedDict.of({
                    "scenario": FrozenOrderedDict.of({"Mutant": missed()}),
                    "summary": summary,
                }),
            ),
        }),
        default=dict,
    )


def test_mutation_runs_cargo_mutants(release: Cargo) -> None:
    mutants = dumps(FrozenList(missed()), default=dict)
    caught = amend(
        release,
        to(
            Cargo,
            mutants=mutants,
            outcomes=outcomes("CaughtMutant"),
        ),
    )
    assert caught.ran("mutation") == Verdict(
        status=Passed(),
        survivors=FrozenOrderedDict.of({"app/src/main.rs::main": 0}),
    )
    options, output = mutants_call(caught)
    assert options == (
        f"{TOOLCHAIN} mutants --config {STANDARDS}/packages/rust/src/standards_rust/config/mutants.toml"
        " --profile test --test-tool nextest --jobs 1"
    )
    assert Path(output).parent == caught.context().logs
    assert FrozenList.of(caught.proptests()) == (("1024", "1", "cc", "1"),)
    missed_run = amend(
        caught, to(Cargo, outcomes=outcomes("MissedMutant"), mutation=2)
    )
    assert missed_run.ran("mutation") == Verdict(
        status=Passed(),
        survivors=FrozenOrderedDict.of({"app/src/main.rs::main": 1}),
    )
    log = missed_run.log("mutation")
    assert "app: 0 killed, 1 survived, 0 untested" in log
    assert "app/src/main.rs: replace main with ()" in log
    slow = FrozenOrderedDict.of({
        "file": MISSED_FILE,
        "name": "replace slow with ()",
        "package": "app",
        "function": FrozenOrderedDict.of({"function_name": "slow"}),
    })
    pair = dumps(FrozenList(missed(), slow), default=dict)
    report = dumps(
        FrozenOrderedDict.of({
            "outcomes": FrozenList(
                FrozenOrderedDict.of({
                    "scenario": FrozenOrderedDict.of({"Mutant": missed()}),
                    "summary": "MissedMutant",
                }),
                FrozenOrderedDict.of({
                    "scenario": FrozenOrderedDict.of({"Mutant": slow}),
                    "summary": "Timeout",
                }),
            ),
        }),
        default=dict,
    )
    timed_out = amend(
        missed_run,
        to(
            Cargo,
            mutants=pair,
            outcomes=report,
            mutation=3,
        ),
    )
    assert timed_out.ran("mutation", ("app",)) == Verdict(
        status=Failed(),
        survivors=FrozenOrderedDict.of({"app/src/main.rs::main": 1}),
    )
    aborted = amend(timed_out, to(Cargo, mutation=4))
    assert aborted.ran("mutation") == Verdict(status=Failed())


def test_mutation_keeps_the_project_s_own_config_and_profile(
    release: Cargo,
) -> None:
    write(
        release.root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": "[profile.mutants]\ninherits = 'test'\n",
        }),
    )
    _ = release.ran("mutation")
    options, _ = mutants_call(release)
    assert options == (
        f"{TOOLCHAIN} mutants --config {STANDARDS}/packages/rust/src/standards_rust/config/mutants.toml --test-tool nextest --jobs 1"
    )
    write(release.root, files=FrozenOrderedDict.of({".cargo/mutants.toml": ""}))
    _ = release.ran("mutation")
    own_options, _ = mutants_call(release)
    assert own_options == f"{TOOLCHAIN} mutants --test-tool nextest --jobs 1"


def test_mutation_skips_without_cargo_or_its_tool_and_fails_when_cargo_cannot_start(
    release: Cargo,
) -> None:
    failed = amend(
        release, to(Cargo, availability=CargoAvailability.BROKEN)
    ).ran("mutation")
    assert isinstance(failed.status, Failed)
    assert failed.status.reason is not None
    assert "No such file or directory" in failed.status.reason.text
    assert (
        amend(release, to(Cargo, missing=FrozenList("cargo"))).ran("mutation")
        == NO_CARGO
    )
    unfound = amend(
        release, to(Cargo, missing=FrozenList("cargo", "cargo-mutants"))
    )
    assert unfound.ran("mutation") == NO_CARGO
    assert amend(release, to(Cargo, missing=FrozenList("cargo-mutants"))).ran(
        "mutation",
    ) == cargo_installed("cargo-mutants", "CARGO_MUTANTS")
    untested = amend(release, to(Cargo, missing=FrozenList("cargo-nextest")))
    assert untested.ran("mutation") == NO_NEXTEST
    assert not FrozenList.of(untested.called())


def test_unused_dependencies_runs_cargo_machete_and_skips_without_it(
    release: Cargo,
) -> None:
    assert release.ran("unused-dependencies") == Verdict(status=Passed())
    assert release.last_call() == f"{TOOLCHAIN} machete"
    assert release.log("unused-dependencies") == "unused: none\n"
    unused = amend(release, to(Cargo, machete=1))
    assert unused.ran("unused-dependencies") == Verdict(status=Failed())
    failed = amend(
        release, to(Cargo, availability=CargoAvailability.BROKEN)
    ).ran("unused-dependencies")
    assert isinstance(failed.status, Failed)
    assert failed.status.reason is not None
    assert "No such file or directory" in failed.status.reason.text
    unfound = amend(release, to(Cargo, missing=FrozenList("cargo")))
    assert unfound.ran("unused-dependencies") == NO_CARGO
    untooled = amend(
        release, to(Cargo, missing=FrozenList("cargo", "cargo-machete"))
    )
    assert untooled.ran("unused-dependencies") == NO_CARGO
    uninstalled = amend(release, to(Cargo, missing=FrozenList("cargo-machete")))
    assert uninstalled.ran("unused-dependencies") == cargo_installed(
        "cargo-machete",
        "CARGO_MACHETE",
    )
    assert not FrozenList.of(uninstalled.called())


RUST_MANIFEST: Final = """\
[package]
name = "fixture"
version = "0.1.0"
edition = "2024"
description = "Fixture crate"
license = "MIT OR Apache-2.0"
repository = "https://github.com/JimLundin/standards"
readme = false
keywords = ["testing"]
categories = ["development-tools"]
publish = false
"""
RUST_LIBRARY: Final = """\
pub const fn answer() -> i32 {
    7
}
"""
UNWRAPPING_INTEGRATION_TEST: Final = """\
fn parsed(value: Option<i32>) -> i32 {
    value.unwrap()
}

#[test]
fn unwrapping_helper_runs() {
    assert_eq!(parsed(Some(fixture::answer())), 7);
}
"""


def crate(tmp_path: Path, files: OrderedMapping[str, str]) -> Context:
    project = repository(tmp_path)
    write(project, files=files)
    return real(project)


@pytest.mark.skipif(
    not installed(),
    reason="the nightly toolchain isn't installed",
)
def test_lint_uses_each_packages_policy_across_a_dev_dependency(
    tmp_path: Path,
) -> None:
    source = (
        "use std::fs::File as HostFile;\n"
        "pub fn read() -> Option<HostFile> {\n"
        '    let _ = std::fs::read("unused");\n'
        '    let _ = option_env!("UNUSED");\n'
        "    None\n}\n"
    )
    given = crate(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": (
                '[workspace]\nresolver = "3"\n'
                'members = ["clean/model"]\n'
                '[workspace.lints.clippy]\nall = { level = "deny", priority = -1 }\n'
            ),
            "clean/model/Cargo.toml": (
                '[package]\nname = "model"\n'
                'version = "0.1.0"\nedition = "2024"\n'
                '[dev-dependencies]\nreader = { path = "../../reader" }\n'
            ),
            "reader/Cargo.toml": (
                '[package]\nname = "reader"\n'
                'version = "0.1.0"\nedition = "2024"\n'
            ),
            "clean/model/src/lib.rs": source,
            "reader/src/lib.rs": source,
            ".gitignore": "target/\n",
        }),
    )
    policy = given.project / "clean/.clippy.toml"
    blocked = (
        'disallowed-types = ["std::fs::File"]\n'
        'disallowed-methods = ["std::fs::read"]\n'
        'disallowed-macros = ["core::option_env"]\n'
    )
    names = ("model", "reader")
    assert ran(given, "lint", names).status == Passed()
    _ = policy.write_text(blocked, encoding="utf-8")
    verdict = ran(given, "lint", names)
    assert verdict.status == Failed()
    assert verdict.passed == FrozenOrderedSet("reader")
    assert FrozenOrderedSet.of(
        (str(found.path), found.rule) for found in verdict.findings
    ) == FrozenOrderedSet(
        ("clean/model/src/lib.rs", "clippy::disallowed_types"),
        ("clean/model/src/lib.rs", "clippy::disallowed_methods"),
        ("clean/model/src/lib.rs", "clippy::disallowed_macros"),
    )
    _ = policy.write_text(
        'disallowed-types = ["std::fs::File"]\n', encoding="utf-8"
    )
    edited = ran(given, "lint", names)
    assert FrozenOrderedSet.of(
        found.rule for found in edited.findings
    ) == FrozenOrderedSet("clippy::disallowed_types")
    _ = policy.rename(given.project / "reader/clippy.toml")
    moved = ran(given, "lint", names)
    assert moved.passed == FrozenOrderedSet("model")
    assert FrozenOrderedSet.of(
        str(found.path) for found in moved.findings
    ) == FrozenOrderedSet("reader/src/lib.rs")
    (given.project / "reader/clippy.toml").unlink()
    assert ran(given, "lint", names).status == Passed()


@pytest.mark.skipif(
    not installed(),
    reason="the nightly toolchain isn't installed",
)
def test_project_domain_pairs_keep_primitive_arithmetic_denied(
    tmp_path: Path,
) -> None:
    operators = """pub mod picture {
    pub struct Point(pub i16);
    pub struct Shift(pub i16);
    impl std::ops::Add<Shift> for Point {
        type Output = Self;
        fn add(self, d: Shift) -> Self { Self(self.0.wrapping_add(d.0)) }
    }
    impl std::ops::Sub<Shift> for Point {
        type Output = Self;
        fn sub(self, d: Shift) -> Self { Self(self.0.wrapping_sub(d.0)) }
    }
    impl std::ops::Add<i16> for Point {
        type Output = Self;
        fn add(self, d: i16) -> Self { Self(self.0.wrapping_add(d)) }
    }
}
use picture::{Point, Shift};
pub fn move_by(p: Point, d: Shift) -> Point { p + d }
pub fn undo(p: Point, d: Shift) -> Point { p - d }
"""
    given = crate(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": (
                '[package]\nname = "model"\nversion = "0.1.0"\nedition = "2024"\n'
                '[lints.clippy]\narithmetic_side_effects = "deny"\n'
            ),
            "src/lib.rs": operators,
            ".clippy.toml": 'arithmetic-side-effects-allowed-binary = [["picture::Point", "picture::Shift"]]\n',
            ".gitignore": "target/\n",
        }),
    )
    assert ran(given, "lint", ("model",)).status == Passed()
    _ = (given.project / "src/lib.rs").write_text(
        operators
        + "pub fn raw(p: Point, d: i16) -> Point { p + d }\n"
        + "pub fn count(a: u16, b: u16) -> u16 { a - b }\n",
        encoding="utf-8",
    )
    verdict = ran(given, "lint", ("model",))
    assert FrozenOrderedSet.of(
        found.line
        for found in verdict.findings
        if found.rule == "clippy::arithmetic_side_effects"
    ) == FrozenOrderedSet(20, 21)


@pytest.mark.skipif(
    not installed(),
    reason="the nightly toolchain isn't installed",
)
def test_inherited_lints_allow_match_and_explicit_map_or_advice(
    tmp_path: Path,
) -> None:
    matching = (
        "pub fn size(label: Option<&str>) -> usize {\n"
        "    match label {\n"
        "        Some(text) => text.len(),\n"
        "        None => 0,\n"
        "    }\n}\n"
    )
    given = crate(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": (
                '[workspace]\nresolver = "3"\nmembers = ["model"]\n'
                '[workspace.lints.clippy]\nnursery = { level = "deny", priority = -1 }\n'
                'missing_const_for_fn = "allow"\n'
            ),
            "model/Cargo.toml": (
                '[package]\nname = "model"\n'
                'version = "0.1.0"\nedition = "2024"\n[lints]\nworkspace = true\n'
            ),
            "model/src/lib.rs": matching,
            ".gitignore": "target/\n",
        }),
    )
    assert ran(given, "lint", ("model",)).status == Passed()
    source = given.project / "model/src/lib.rs"
    _ = source.write_text(
        "pub fn size(label: Option<&str>) -> usize { label.map_or(0, str::len) }\n",
        encoding="utf-8",
    )
    assert ran(given, "lint", ("model",)).status == Passed()
    manifest = given.project / "Cargo.toml"
    explicit = manifest.read_text(encoding="utf-8") + (
        'option_if_let_else = { level = "forbid" }\n'
    )
    _ = manifest.write_text(explicit, encoding="utf-8")
    assert ran(given, "lint", ("model",)).status == Passed()
    assert manifest.read_text(encoding="utf-8") == explicit


@pytest.mark.skipif(
    not installed(),
    reason=f"nightly with {CORE_TARGET} isn't installed",
)
def test_core_reuses_the_build_of_an_unchanged_library(tmp_path: Path) -> None:
    given = crate(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": (
                '[package]\nname = "fingerprint_fixture"\nversion = "0.1.0"\n'
                'edition = "2024"\n'
            ),
            "src/lib.rs": "#![no_std]\npub const VALUE: u32 = 1;\n",
            ".gitignore": "target/\n",
        }),
    )
    library = ("fingerprint_fixture",)
    checked = "Checking fingerprint_fixture "
    assert ran(given, "core", library) == Verdict(status=Passed())
    assert log(given, check="core").count(checked) == 1
    assert ran(given, "core", library) == Verdict(status=Passed())
    assert log(given, check="core").count(checked) == 1


class GuardScope(Enum):
    MODULE = "module"
    CRATE = "crate"


@pytest.mark.skipif(
    not installed(),
    reason="the nightly toolchain isn't installed",
)
@pytest.mark.parametrize(
    "guard", FrozenList(GuardScope.MODULE, GuardScope.CRATE)
)
def test_only_a_crate_wide_cfg_test_lets_a_test_helper_unwrap(
    tmp_path: Path,
    *,
    guard: GuardScope,
) -> None:
    clippy = (
        f"{(STANDARDS / 'packages/rust/src/standards_rust/config/clippy.toml').read_text(encoding='utf-8')}\n"
        "allow-unwrap-in-tests = true\n"
    )
    wrapped = "\n".join(
        f"    {line}" if line else ""
        for line in UNWRAPPING_INTEGRATION_TEST.splitlines()
    )
    test = (
        f"#![cfg(test)]\n\n{UNWRAPPING_INTEGRATION_TEST}"
        if guard is GuardScope.CRATE
        else f"#[cfg(test)]\nmod integration {{\n{wrapped}\n}}\n"
    )
    given = crate(
        tmp_path,
        FrozenOrderedDict.of({
            "Cargo.toml": RUST_MANIFEST,
            "clippy.toml": clippy,
            "src/lib.rs": RUST_LIBRARY,
            "tests/integration.rs": test,
            ".gitignore": "target/\n",
        }),
    )
    exceptions = ran(given, "exceptions")
    assert exceptions.status == (
        Passed() if guard is GuardScope.CRATE else Failed()
    )
    if guard is GuardScope.CRATE:
        assert ran(given, "lint", ("fixture",)) == Verdict(status=Passed())


def test_mutation_mutates_the_selected_packages_and_passes_with_survivors(
    release: Cargo,
) -> None:
    mutants = dumps(FrozenList(missed()), default=dict)
    mutated = amend(
        release,
        to(
            Cargo,
            mutants=mutants,
            outcomes=outcomes("MissedMutant"),
            mutation=2,
        ),
    )
    verdict = mutated.ran("mutation", ("core", "app"))
    assert isinstance(verdict.status, Passed)
    options, _ = mutants_call(mutated)
    assert " --package core --package app " in f"{options} "


def analyzer_installed() -> bool:
    listed = run(
        "rustup",
        "component",
        "list",
        "--toolchain",
        RUST,
        "--installed",
    )
    return any(
        line.startswith("rust-analyzer") for line in listed.stdout.splitlines()
    )


UNUSED_LIBRARY: Final = """\
pub fn only_tests() -> u8 { 1 }
pub struct Inner { pub shown: u8, pub hidden: u8 }
pub fn make() -> Inner { Inner { shown: 1, hidden: 2 } }
pub enum Mode { Loud, Quiet }
pub fn mode(quiet: bool) -> Mode { if quiet { Mode::Quiet } else { Mode::Loud } }
pub trait Speak { fn speak(&self) -> u8; }
pub trait Other { fn other(&self) -> u8; }
pub struct Dog;
impl Speak for Dog { fn speak(&self) -> u8 { 3 } }
pub struct Wrap(pub u8);
macro_rules! getter {
    ($t:ident) => { impl $t { pub fn get(&self) -> u8 { 0 } } };
}
pub struct First;
pub struct Second;
getter!(First);
getter!(Second);
macro_rules! helpers { () => { pub fn helper() -> u8 { 0 } }; }
pub mod one { helpers!(); }
pub mod two { helpers!(); }
"""
UNUSED_APP: Final = """\
use lib_a::Speak as _;
struct Cat;
impl lib_a::Other for Cat { fn other(&self) -> u8 { 5 } }
fn bound<T: lib_a::Speak>(_: &T) {}
fn main() {
    bound(&lib_a::Dog);
    let inner: lib_a::Inner = lib_a::make();
    let loud = matches!(lib_a::mode(false), lib_a::Mode::Loud);
    let _ = lib_a::Wrap(4);
    let _ = (inner.shown, loud, lib_a::Dog.speak(), Cat);
    let _ = lib_a::First.get() + lib_a::Second.get();
    let _ = lib_a::one::helper() + lib_a::two::helper();
}
"""


@pytest.mark.skipif(
    not analyzer_installed(),
    reason="nightly with rust-analyzer isn't installed",
)
def test_unused_public_reports_the_planted_items_of_a_real_workspace(
    root: Path,
) -> None:
    edition = 'version = "0.1.0"\nedition = "2024"\n'
    write(
        root,
        files=FrozenOrderedDict.of({
            "Cargo.toml": (
                '[workspace]\nmembers = ["lib_a", "app", "published"]\nresolver = "3"\n'
            ),
            "lib_a/Cargo.toml": (
                f'[package]\nname = "lib_a"\n{edition}publish = false\n'
            ),
            "lib_a/src/lib.rs": UNUSED_LIBRARY,
            "lib_a/tests/only.rs": (
                "#[test]\nfn only() { assert_eq!(lib_a::only_tests(), 1); }\n"
            ),
            "app/Cargo.toml": (
                f'[package]\nname = "app"\n{edition}publish = false\n'
                '[dependencies]\nlib_a = { path = "../lib_a" }\n'
            ),
            "app/src/main.rs": UNUSED_APP,
            "published/Cargo.toml": f'[package]\nname = "published"\n{edition}',
            "published/src/lib.rs": "pub fn unused() {}\n",
            ".gitignore": "target\n",
        }),
    )
    verdict = ran(real(root), "unused-public")
    assert isinstance(verdict.status, Failed)
    assert [(found.rule, found.line) for found in verdict.findings] == [
        ("unused-public:only_tests", 1),
        ("unused-public:Inner::hidden", 2),
        ("unused-public:Mode::Quiet", 4),
        ("unused-public:helper", 19),
        ("unused-public:helper", 20),
    ]
    *_, last = verdict.findings
    assert "uses are unknown" in last.message


def test_rules_reports_each_match_with_its_rules_note(cargo: Cargo) -> None:
    match = FrozenOrderedDict.of({
        "file": "core/src/lib.rs",
        "range": FrozenOrderedDict.of({
            "start": FrozenOrderedDict.of({"line": 0, "column": 0}),
            "end": FrozenOrderedDict.of({"line": 0, "column": 5}),
        }),
        "ruleId": "pub-field-private-struct",
        "message": "reaches no further",
        "note": "drop the `pub`",
    })
    probed = amend(
        cargo, to(Cargo, probe=1, probed=f"{dumps(match, default=dict)}\n")
    )
    verdict = probed.ran("rules")
    reported = Finding(
        rule="pub-field-private-struct",
        message="reaches no further; fix: drop the `pub`",
        path=PurePosixPath("core/src/lib.rs"),
        line=1,
    )
    assert FrozenOrderedSet.of(verdict.findings) == FrozenOrderedSet(reported)
    every, core = probed.called("uvx")
    config = (
        STANDARDS / "packages/rust/src/standards_rust/config/rules/sgconfig.yml"
    )
    assert f"--config {config.as_posix()} " in every
    assert every.endswith("-- app/src/main.rs core/src/lib.rs")
    core_config = (
        STANDARDS
        / "packages/rust/src/standards_rust/config/rules-core/sgconfig.yml"
    )
    assert f"--config {core_config.as_posix()} " in core
    assert core.endswith("-- core/src/lib.rs")


MACRO_SCOPE: Final = (
    "fn helper() {\n"
    "    assert_eq /* test comparison */ !(1, 1);\n"
    "    core::assert_ne!(1, 2);\n"
    "    assert!(true);\n"
    '    panic!("unexpected");\n'
    "    foreign::assert_eq!(1, 1);\n"
    "    vec![1];\n"
    '    format!("{}", 1);\n'
    "}\n"
)


def test_rules_use_test_file_role_for_comparison_macros(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "app/src/main.rs": (
                MACRO_SCOPE
                + "#[test] fn unit_test() { std::assert_eq!(1, 1); }\n"
            ),
            "app/src/helper_tests.rs": MACRO_SCOPE,
            "app/tests/support/helper.rs": MACRO_SCOPE,
            "app/tests/data/inert.rs": MACRO_SCOPE,
        }),
    )
    reported = ran(real(root), "rules")
    assert FrozenList.of(
        (str(found.path), found.line)
        for found in reported.findings
        if found.rule == "construct-macro"
    ) == FrozenList.of(
        (path, line)
        for path, lines in (
            ("app/src/helper_tests.rs", (4, 5, 6, 7)),
            ("app/src/main.rs", (2, 3, 4, 5, 6, 7)),
            ("app/tests/support/helper.rs", (4, 5, 6, 7)),
        )
        for line in lines
    )


ASYNC_FORMS: Final = (
    "pub async fn load(key: u8) -> u8 {\n"
    "    let pending = async move { key };\n"
    "    let task = async |seed: u8| seed;\n"
    "    pending.await + task(key).await\n"
    "}\n"
)


def test_the_core_rules_report_async_in_a_core_file_only(root: Path) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "core/src/lib.rs": ASYNC_FORMS,
            "app/src/main.rs": ASYNC_FORMS,
        }),
    )
    verdict = ran(real(root), "rules")
    assert FrozenList.of(
        (str(found.path), found.line)
        for found in verdict.findings
        if found.rule == "core-no-async"
    ) == (
        ("core/src/lib.rs", 1),
        ("core/src/lib.rs", 2),
        ("core/src/lib.rs", 3),
        ("core/src/lib.rs", 4),
        ("core/src/lib.rs", 4),
    )


END_TO_END: Final = "app/tests/cli.rs"
UNDECLARED: Final = "app/tests/rules.rs"
BINARY_RUN: Final = '#[test]\nfn run() {\n    let _ = Command::new(env!("CARGO_BIN_EXE_app"));\n}\n'


def binary_runs(
    root: Path,
    *,
    count: int,
) -> OrderedMapping[str, FrozenList[int | None]]:
    write(
        root,
        files=FrozenOrderedDict.of({
            END_TO_END: BINARY_RUN * count,
            UNDECLARED: BINARY_RUN * count,
            "checks.toml": f'[[e2e]]\npath = "{END_TO_END}"\n',
        }),
    )
    track(root / "checks.toml")
    found = FrozenList.of(
        found
        for found in ran(real(root), "rules").findings
        if found.rule == "starts-own-program"
    )
    return FrozenOrderedDict.of({
        path: FrozenList.of(
            run.line for run in found if run.path == PurePosixPath(path)
        )
        for path in (END_TO_END, UNDECLARED)
    })


def test_a_declared_end_to_end_suite_starts_the_binary_up_to_the_cap(
    root: Path,
) -> None:
    assert binary_runs(root, count=E2E_RUNS) == FrozenOrderedDict.of({
        END_TO_END: FrozenList(),
        UNDECLARED: FrozenList.of(3 + 4 * index for index in range(E2E_RUNS)),
    })


def test_a_declared_end_to_end_suite_past_the_cap_is_reported_once(
    root: Path,
) -> None:
    found = binary_runs(root, count=E2E_RUNS + 1)
    assert found.get(END_TO_END) == (3 + 4 * E2E_RUNS,)


def test_rules_fails_naming_an_end_to_end_suite_that_is_no_file(
    cargo: Cargo,
) -> None:
    write(
        cargo.root,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[e2e]]\npath = "gone.rs"\n'
        }),
    )
    track(cargo.root / "checks.toml")
    assert value(
        scanned(cargo.context(), scans=rule_scans, selected=FrozenList())
        > runtime.run
    ) == Verdict(status=Failed())
    assert cargo.log("rules").startswith("checks.toml: e2e 1 names no test")
    assert FrozenList.of(cargo.called("uvx")) == ()


def core_async(given: Context) -> Iterator[str | None]:
    return (
        str(found.path) if found.path else None
        for found in ran(given, "rules").findings
        if found.rule == "core-no-async"
    )


def test_a_crate_moved_from_shell_to_core_is_scanned_as_core(
    root: Path,
) -> None:
    write(
        root,
        files=FrozenOrderedDict.of({
            "core/src/lib.rs": "pub async fn load() {}\n",
        }),
    )
    manifests(root, layered="core")
    shelled = real(root)
    assert FrozenList.of(core_async(shelled)) == ()
    manifests(root)
    cored = real(root)
    assert FrozenList.of(core_async(cored)) == ("core/src/lib.rs",)


def test_rules_fails_naming_a_manifest_it_cannot_read(cargo: Cargo) -> None:
    write(
        cargo.root, files=FrozenOrderedDict.of({"Cargo.toml": "[workspace\n"})
    )
    verdict = cargo.ran("rules")
    assert isinstance(verdict.status, Failed)
    assert cargo.log("rules").startswith("rules: ")
    assert FrozenList.of(cargo.called("uvx")) == ()


def test_rules_fails_when_ast_grep_errs(cargo: Cargo) -> None:
    broken = amend(cargo, to(Cargo, probe=6))
    assert value(
        scanned(broken.context(), scans=rule_scans, selected=FrozenList())
        > runtime.run
    ) == Verdict(status=Failed())
    assert FrozenList.of(broken.called("uvx"))
