from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

from checks.base.values import Passed
from checks.cli import commanded
from checks.languages import skills
from checks.languages.judging import exceptions_at
from checks.plan.package import Package
from checks.runtime.process import SUBPROCESSES
from standards_testkit import shells
from standards_testkit.helpers import ok
from standards_testkit.shells import context
from standards_testkit.worktrees import held, tracked, tracked_project, write
from std import runtime
from std.collections import FrozenList, FrozenOrderedDict, OrderedMapping
from std.record import amend, to
from std.result import Ok, Result
from std.schema import Malformed

from standards_python.languages.python import LANGUAGE
from tests.remedies import CHECKS

PYPROJECT: Final = """\
[project]
name = "app"

[tool.standards]
pure = ["yaml"]

[[tool.importlinter.contracts]]
name = "layers"
type = "layers"
containers = ["app"]
layers = ["(__main__)", "shell", "core"]
"""
SKILL_MD: Final = ".agents/skills/standards-python/SKILL.md"
EXAMPLES_MD: Final = ".agents/skills/standards-python/examples.md"


def generated(tmp_path: Path) -> str:
    write(
        tmp_path,
        files=FrozenOrderedDict.of({
            "checks.toml": '[[part]]\nlanguage = "python"\npath = "app"\n',
            "app/pyproject.toml": PYPROJECT,
        }),
    )
    exceptions = ok(exceptions_at(tmp_path))
    found = skills.taught(
        tmp_path,
        standards=str(tmp_path),
        loaders=FrozenOrderedDict.of({
            "python": partial(
                loaded, amend(LANGUAGE, to(Package, formatter=None))
            ),
        }),
        exceptions=exceptions,
        paths=FrozenList(),
    )
    given = context(tmp_path)
    wanted = ok(skills.wanted(found, context=given) > runtime.run)
    return wanted.get(PurePosixPath(SKILL_MD), "")


def loaded(package: Package) -> Result[Package, Malformed]:
    return Ok(package)


def test_the_python_skill_carries_the_in_process_rules_under_their_topics(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    general, core = text.split("## In core modules")
    assert "(`guarded-vendor-calls`)" in general
    assert "(`direct-io`)" in general
    assert "serve(server) > run" in general
    assert "await server.run_stdio_async()" in general
    assert "(`IMM004`)" in general
    assert "(`failure-overlap`)" in general
    assert "(`record-field-value-type`)" in general
    assert "(`record-key-policy`)" in general
    assert "(`decode-report-record`)" in general
    assert "@keyed(camel)" in general
    assert '@record(unknown="ignore")' in general
    assert "(`STR002`)" in general
    assert "(`PUR002`)" in general
    assert "(`PUR001`)" in core
    assert "(`PUR003`)" in core


def test_the_python_skill_explains_foreground_commands(tmp_path: Path) -> None:
    general = generated(tmp_path)
    assert "std.command.executed" in general
    assert "command_status" in general
    assert "(`logged-command`)" in general
    assert ">> checked" in general
    assert "command_logged" not in general
    assert "(`file-metadata-pipeline`)" in general
    assert "path >> file_kind" in general
    assert "stdin=INHERIT" in general
    assert "stdout=PARENT_STDERR, stderr=INHERIT" in general
    assert "ToFile" in general
    assert "stderr=MERGED" in general
    assert (
        "(argv >> executed(stops=Stops.GROUP)).limited(seconds=seconds)"
        in general
    )
    assert "TimedOut" in general


def test_the_python_skill_preserves_file_write_modes(tmp_path: Path) -> None:
    general = generated(tmp_path)
    assert 'write(bytes, mode="replace")' in general
    assert 'write(str, mode="append")' in general
    assert 'write(bytes, mode="exclusive")' in general
    assert "FileExistsError" in general


def test_the_python_skill_names_the_core_modules_and_the_pure_list(
    tmp_path: Path,
) -> None:
    assert (
        "- In `app`, the layer contracts in `app/pyproject.toml` make"
        " `app.core` core, and `[tool.standards] pure` lists `yaml`.\n"
    ) in generated(tmp_path)


def skill_bytes(root: Path) -> OrderedMapping[Path, bytes]:
    return FrozenOrderedDict.of_pairs(
        (path.relative_to(root), path.read_bytes())
        for path in sorted((root / ".agents/skills").rglob("*.md"))
    )


def test_generated_python_skills_pass_format_and_lint_and_regenerate_identically(
    tmp_path: Path,
) -> None:
    root = tracked_project(
        tmp_path / "project",
        files=FrozenOrderedDict.of({
            "checks.toml": CHECKS,
            "pyproject.toml": PYPROJECT,
        }),
    )
    given = shells.real(root, tools=SUBPROCESSES)
    command = shells.shell(
        root, tools=given.tools, environment=given.environment
    )
    assert commanded(command, given=("skills",)) == 0
    first = skill_bytes(root)
    assert first.get(Path(SKILL_MD))
    assert first.get(Path(EXAMPLES_MD))
    tracked(root)
    ready = shells.real(root, tools=SUBPROCESSES)
    for name in ("format", "lint", "skills"):
        verdict = shells.checked("python", check=name, given=ready)
        log = held(ready.logs / f"{name}.log")
        assert verdict.status == Passed(), f"skills → {name}\n{log}"
    assert commanded(command, given=("skills",)) == 0
    assert skill_bytes(root) == first


def test_the_python_skill_composes_commands_and_decodes_checked_output(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "(`dependent-commands`)" in text
    assert "resolve >> command >> arguments >> command > run" in text
    assert "(`utf8-json`)" in text
    assert "decode(Utf8) >> decode(Json(Schema))" in text
    assert "raw stderr" in text


def test_the_python_skill_teaches_external_async_hosts_to_await_the_pipeline(
    tmp_path: Path,
) -> None:
    general = generated(tmp_path)
    assert "await (work > run_async)" in general
    assert "await (work > run_async(core_limit=1))" in general
    assert "await run_async(work)" not in general
    assert "(`run-async-argument`)" in general


def test_the_python_skill_keeps_loop_and_annotation_guidance_compatible(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "for value in values: emit(value)" in text
    assert "for x in xs: print(x)" not in text
    assert "name the element type" in text
    assert "name the element type, `dict[str, int]`" not in text
    assert "accept `OrderedSequence[T]`" in text
    assert "accept `OrderedMapping[K, V]`" in text


def test_the_python_skill_distinguishes_absence_from_repeated_none(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "(`limit-duplicates`)" in text
    assert "match ids ^ duplicated(at_most=1)" in text
    assert "if ids ^ duplicated(at_most=1)" in text
    assert "[None]" in text
    assert "unread" in text


def test_the_python_skill_preserves_environment_and_directory_ownership(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "(`command-environment`)" in text
    assert "env_add=overrides" in text
    assert "env={}" in text
    assert "(`scratch-directory`)" in text
    assert "TMPDIR" in text
    assert "during(workspace >> check)" in text
    assert "caller owns cleanup" in text


def test_guidance_routes_measurements_and_core_errors(tmp_path: Path) -> None:
    general = generated(tmp_path)
    assert "(`telemetry-over-logging`)" in general
    assert "send aggregate counts as OpenTelemetry metrics" in general
    assert "return Err(ValueError())" in general
    assert "if not ok: return Err(problem)" in general
    assert "Pass computed values into core" in general


def test_protobuf_guidance_preserves_the_original_wire(tmp_path: Path) -> None:
    general = generated(tmp_path)
    assert "(`protobuf-input`)" in general
    assert "decode(Protobuf(Index))" in general
    assert "fields(data)" in general
    assert "including each tag and length" in general


def test_metrics_and_job_counts_preserve_scope(tmp_path: Path) -> None:
    text = generated(tmp_path)
    assert "(`shared-cpu-reservation`)" in text
    assert "jobs.built_by(reserved_cores(at_most=4, wait=True))" in text
    assert "reserve(jobs >> mutants)" in text
    assert "reserved_cores(at_most=3) >> partial(add, 1)" in text
    assert "without waiting" in text
    assert "(`metric-export`)" in text
    assert (
        'streamed(survivors.items()) >> survivor ^ write_metrics("standards")'
        in text
    )
    assert 'counter("checks.runs", delta=1)' in text
    assert "including zeros" in text
    assert "shared timestamp" in text


def test_validation_guidance_distinguishes_schema_and_wire(
    tmp_path: Path,
) -> None:
    general = generated(tmp_path)
    assert "(`validate-parsed-value`)" in general
    assert "validated(value, Schema)" in general
    assert "whole mapping or sequence" in general
    assert "Invalid JSON into Invalid data" in general
    assert "Keep `decode(Schema)` in a larger pipeline" in general


def test_toml_and_omission_guidance_preserve_input_meaning(
    tmp_path: Path,
) -> None:
    general = generated(tmp_path)
    assert "(`toml-scalar-order`)" in general
    assert "quoted TOML strings" in general
    assert "FrozenTomlValue" in general
    assert "(`copied-record-defaults`)" in general
    assert "validated(values, Schema)" in general
    assert "explicit zero and repeated options" in general
    assert 'depth: Annotated[int, Help(text="maximum hops")] = 1' in general


def test_sdk_guidance_keeps_the_work_inside_the_callable(
    tmp_path: Path,
) -> None:
    general = generated(tmp_path)
    assert "(`asyncio-to-thread`)" in general
    assert "blocking.call(partial(worktree, folder))" in general
    assert "zero-argument synchronous" in general
    assert "catching=OSError" in general
    assert "Ok and Err" in general
    assert "cleanup" in general


def test_sqlite_guidance_distinguishes_input_and_subscription_scope(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "db[acquire](summary)" in text
    assert "db.built_by(acquire(path))" in text
    assert "entered(partial(database, path), catching=Error)" in text
    assert "@catching(Error)" in text
    assert "opening thread" in text


def test_file_operations_keep_absence_local_to_the_chosen_step(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "(path >> unlinked).on(FileNotFoundError) | Ok(None)" in text
    assert "removal alone" in text
    assert "missing executable" in text
    assert "dependencies >> resolved_path ^ FrozenList" in text
    assert (
        "blocking.call(partial(path.resolve, strict=True), catching=OSError)"
        in text
    )
    assert "blocking.call(path.resolve, catching=OSError)" in text


def test_directory_creation_preserves_the_callers_policy(
    tmp_path: Path,
) -> None:
    text = generated(tmp_path)
    assert "folder >> ensured_directory" in text
    assert "parents=True, exist_ok=True" in text
    assert "prepare_parent >> locked[guard](replace)" in text
    assert "existing parent" in text
