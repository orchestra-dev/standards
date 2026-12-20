from pathlib import Path
from typing import Final
lazy from collections.abc import Iterable

from std.collections import FrozenList
from std.result import Err, Ok, Result
from std.schema import Malformed

from checks.base.values import Reason, Skipped, Verdict
from checks.plan.declaration import Invocation, SeparateStreams
from checks.runtime.process import captured
from checks.runtime.runner import log_of
lazy from checks.plan.declaration import Context

NO_UVX: Final = Verdict(
    status=Skipped(reason=Reason(text="uvx not installed", fix="install uvx")),
)


def logged_text(path: Path) -> str:
    return path.read_bytes().decode(errors="replace") if path.is_file() else ""


def ast_grep_cli(context: Context) -> FrozenList[str]:
    return FrozenList((
        "uvx",
        "-q",
        "--from",
        f"ast-grep-cli=={context.pins.AST_GREP}",
        "ast-grep",
    ))


def piped(
    context: Context,
    *,
    argv: Iterable[str],
    text: str,
) -> Result[str, Malformed]:
    arguments = FrozenList(argv)
    finished = context.tools.run(
        Invocation(
            argv=arguments,
            cwd=context.project.as_posix(),
            env=context.environment,
            streams=SeparateStreams(stdin=text.encode()),
        ),
    )
    if finished.status:
        shown = " ".join(arguments)
        told = finished.stderr.decode(errors="replace").strip()
        fix = "fix: make the formatter run"
        message = f"`{shown}` exited {finished.status}: {told}; {fix}"
        return Err(Malformed(message=message))
    return Ok(finished.stdout.decode())


def into(
    context: Context,
    *,
    check: str,
    name: str,
    argv: Iterable[str],
) -> int:
    output = context.logs / name
    return captured(
        context,
        argv=argv,
        output=output,
        log=log_of(context, name=check),
    )
