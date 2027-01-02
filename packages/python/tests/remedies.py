from typing import Final

from checks.base.exceptions import RuleId
from checks.base.guidance import Reach
from std.collections import FrozenList
from std.record import record

PROJECT: Final = """\
[project]
name = "remedies"
version = "0.1.0"
requires-python = ">=3.15"
dependencies = ["std"]

[tool.uv.sources]
std = { path = "dependencies/std" }

[tool.standards]
pure = ["std.collections", "std.record"]
interfaces = [
{interfaces}
]

[[tool.importlinter.contracts]]
name = "the shell is above the core"
type = "layers"
containers = ["remedies"]
layers = ["shell", "core"]
exhaustive = true

[tool.pytest]
addopts = ["--hypothesis-profile=fast", "-m", "not slow"]

[tool.mutmut]
pytest_add_cli_args = ["--hypothesis-profile=mutation"]
"""
CHECKS: Final = '[[part]]\nlanguage = "python"\npath = "."\n'
CHECKED_POSITION: Final = """\
from std.collections import FrozenList
from std.record import record
from std.result import Err, Ok, Result


@record
class Capture:
    samples: FrozenList[int]


@record
class InvalidPosition:
    position: int


def sample_at(
    capture: Capture,
    *,
    position: int,
) -> Result[int, InvalidPosition]:
    samples: FrozenList[int] = capture.samples
    if position < 0 or position >= len(samples):
        return Err(InvalidPosition(position=position))
    sample = samples[position]
    return Ok(sample)
"""
QUEUE_BEFORE: Final = "held: Queue[Result[A, E]] = Queue(maxsize=1)"
QUEUE_AFTER: Final = "held = Queue[Result[A, E]](maxsize=1)"
QUEUE: Final = f"""\
from asyncio import Queue

from std.result import Result


def channel[A, E](first: Result[A, E]) -> Queue[Result[A, E]]:
    {QUEUE_BEFORE}
    held.put_nowait(first)
    return held
"""


def rule_path(rule: str, *, reach: Reach = Reach.EVERYWHERE) -> str:
    layer = "core" if reach is Reach.CORE else "shell"
    return f"src/remedies/{layer}/{rule.replace('-', '_')}.py"


@record
class Rewrite:
    rule: RuleId
    source: str
    before: str
    after: str

    @property
    def path(self) -> str:
        return rule_path(self.rule)

    @property
    def expected(self) -> str:
        return self.source.replace(self.before, self.after)


REWRITES: Final = FrozenList(
    Rewrite(
        rule=RuleId("declarations-are-final"),
        source="from typing import Final\n\nLIMIT = 3\n",
        before="LIMIT =",
        after="LIMIT: Final =",
    ),
    Rewrite(
        rule=RuleId("immutable-constructors"),
        source="""\
from std.collections import FrozenList, OrderedSequence


def snapshot(rows: OrderedSequence[int]) -> OrderedSequence[int]:
    return list(reversed(rows))
""",
        before="return list(",
        after="return FrozenList.of(",
    ),
    Rewrite(
        rule=RuleId("immutable-literals"),
        source="""\
from std.collections import FrozenList, OrderedSequence


def defaults() -> OrderedSequence[int]:
    return [1]
""",
        before="[1]",
        after="FrozenList(1)",
    ),
    Rewrite(
        rule=RuleId("rewrap-the-domain-type"),
        source="""\
from decimal import Decimal
from typing import NewType

Money = NewType("Money", Decimal)


def doubled(total: Money) -> Decimal:
    return total * 2
""",
        before="return total * 2",
        after="return Money(total * 2)",
    ),
    Rewrite(
        rule=RuleId("variadic-tuple"),
        source="""\
from std.collections import FrozenList, OrderedSequence


def selected(rows: OrderedSequence[int]) -> OrderedSequence[int]:
    return tuple(row for row in rows if row > 0)
""",
        before="tuple(",
        after="FrozenList.of(",
    ),
    Rewrite(
        rule=RuleId("records-are-already-final"),
        source="""\
from typing import final

from std.record import error, record


@final
@record
class Order:
    amount: int


@final
@error
class MissingOrderError(Exception):
    order: int
""",
        before="@final\n@record",
        after="@record",
    ),
)


COMPOSED_WORK: Final = """\
from std.effect import Effect, Steps, do, effect
from std.result import Result


@do
def doubled(work: Effect[int, OSError]) -> Steps[int, OSError]:
    value = yield from work
    return value * 2


@effect
async def delivered(work: Effect[int, OSError]) -> Result[int, OSError]:
    return await work
"""


LANGUAGE_TRAITS: Final = """\
from collections.abc import Iterable
from enum import Enum, auto, unique
from typing import Final

from std.collections import FrozenList, FrozenOrderedDict
from std.record import record


class Family(Enum):
    SCRIPT = auto()
    DOCUMENT = auto()


@record
class LanguageInfo:
    family: Family
    suffixes: FrozenList[str]


@unique
class Language(Enum):
    TYPESCRIPT = LanguageInfo(
        family=Family.SCRIPT,
        suffixes=FrozenList(".ts", ".tsx", ".mts", ".cts"),
    )
    JAVASCRIPT = LanguageInfo(
        family=Family.SCRIPT,
        suffixes=FrozenList(".js", ".jsx", ".mjs", ".cjs"),
    )
    MARKDOWN = LanguageInfo(
        family=Family.DOCUMENT,
        suffixes=FrozenList(".md"),
    )


BY_SUFFIX: Final = FrozenOrderedDict.of_pairs(
    (suffix, language)
    for language in Language
    for suffix in language.value.suffixes
)


def needs_script_config(languages: Iterable[Language]) -> bool:
    return any(language.value.family is Family.SCRIPT for language in languages)
"""


COLLECTED_PAYLOADS: Final = """\
from collections.abc import Iterable

from std.codec import Json
from std.effect import do
from std.result import collected


@do
def documents(texts: Iterable[str]):
    return (yield from collected(map(Json.parse, texts)))
"""
DECODED_PAYLOADS: Final = """\
lazy from collections.abc import Iterable

from std.codec import Json, JsonValue, decode
from std.collections import FrozenList
from std.effect import Effect
from std.result import Ok
from std.schema import Malformed
from std.stream import each


def documents(texts: Iterable[str]) -> Effect[FrozenList[JsonValue], Malformed]:
    return Ok(texts) >> each(decode(Json), at_once=1)
"""


PRICE_STEPS: Final = """\
from typing import Final

from std.effect import Steps, do
from std.result import Err
from std.stream import step

LIMIT: Final = 50


@step
@do
def price_items(units: int) -> Steps[int, ValueError]:
    if units < 0:
        yield Err(ValueError(units))
    return units * 10


@step
@do
def apply_discounts(price: int) -> Steps[float, OverflowError]:
    if price > LIMIT:
        yield Err(OverflowError(price))
    return price * 0.9


"""
FORWARDED_PRICE: Final = (
    PRICE_STEPS
    + """\
@step
@do
def total(units: int) -> Steps[float, ValueError | OverflowError]:
    price = yield from (units >> price_items)
    return (yield from (price >> apply_discounts))
"""
)
COMPOSED_PRICE: Final = (
    PRICE_STEPS + "total: Final = price_items >> apply_discounts\n"
)
NESTED_ABSENCE: Final = """\
from asyncio import to_thread

from std.effect import effect
from std.result import Ok


@effect
async def absent(paths):
    return Ok(await to_thread(all, map(missing, paths)))
"""
ABSENCE_PIPELINE: Final = """\
from operator import not_
from pathlib import Path
lazy from os import stat_result
lazy from typing import TypeIs

from std.collections import OrderedSequence
from std.consumers import NoMatch, find_where
from std.effect import Effect
from std.files import link_stat
from std.result import Ok
from std.stream import streamed


def observe(path: Path) -> Effect[stat_result | OSError]:
    return (path >> link_stat).merged()


def missing(observation: stat_result | OSError) -> TypeIs[FileNotFoundError]:
    return isinstance(observation, FileNotFoundError)


def paths_absent(paths: OrderedSequence[Path]) -> Effect[bool]:
    checks = streamed(paths) >> observe >> missing
    return (checks ^ find_where(not_)).on(NoMatch) | Ok(True)
"""
POLLING: Final = """\
from asyncio import sleep


async def ready(scan):
    while True:
        found = await scan
        if found:
            return found
        await sleep(1)
"""
SCHEDULED: Final = """\
from typing import Final
lazy from pathlib import Path

from std.capabilities import retry
from std.codec import Json, decode, encode
from std.effect import Steps, do
from std.files import File, locked, published, read, shared
from std.record import record
from std.result import Err
from std.schedule import Spaced, take
from std.stream import step
lazy from std.files import Held
lazy from std.schema import Malformed
lazy from std.stream import Pipeline

TARGET: Final = 3


@record
class BelowTarget:
    total: int


@step
@do
def at_least_three(total: int) -> Steps[int, BelowTarget]:
    if total < TARGET:
        yield Err(BelowTarget(total=total))
    return total


TOTAL: Final = Json(int)
read_total: Final = read >> decode(TOTAL)
ready: Final = retry(on=BelowTarget)[Spaced(seconds=1) >> take(2)](
    locked[shared(wait=False)](read_total) >> at_least_three
)


def publish_total(
    *,
    to: Path,
) -> Pipeline[Path, int, BelowTarget | Held | Malformed | OSError]:
    return published[ready >> encode(TOTAL) >> File(to)](decode(TOTAL))
"""
FILE_STEPS: Final = """\
from functools import partial
from pathlib import Path
from typing import Final

from std import blocking
from std.codec import Json, decode, encode
from std.effect import Effect, Steps, do
from std.files import (
    File,
    ensured_directory,
    exclusive,
    file_lines,
    locked,
    read,
    resolved_path,
    unlinked,
    with_suffix,
)
from std.record import record
from std.result import Ok
from std.stream import Stream, step
lazy from std.collections import FrozenList, OrderedSequence
lazy from std.files import Held
lazy from std.schema import Malformed
lazy from std.stream import Pipeline


@record
class Config:
    name: str


CONFIG: Final = Json(Config)
source: Final = locked[exclusive()](read >> decode(CONFIG))
checked: Final = encode(CONFIG) >> decode(CONFIG)


def export(*, to: Path) -> Pipeline[Path, str, Held | Malformed | OSError]:
    return source >> encode(CONFIG) >> File(to)


@step
@do
def prepare_parent(target: Path) -> Steps[Path, OSError]:
    yield from (target.parent >> ensured_directory)
    return target


def replace(target: Path) -> Effect[bytes, OSError]:
    return b"new" >> File(target)


guard: Final = with_suffix(".lock") >> exclusive(wait=False)
publish: Final = prepare_parent >> locked[guard](replace)


@step
@do
def clear_report(report: Path) -> Steps[Path, OSError]:
    yield from ((report >> unlinked).on(FileNotFoundError) | Ok(None))
    return report


def labels(path: Path) -> Stream[str, OSError | Malformed]:
    return file_lines(path) >> str.strip


def required_input(path: Path) -> Effect[Path, OSError]:
    return blocking.call(partial(path.resolve, strict=True), catching=OSError)


def best_effort(path: Path) -> Effect[Path, OSError]:
    return blocking.call(path.resolve, catching=OSError)


def destinations(
    dependencies: OrderedSequence[Path],
) -> Effect[FrozenList[Path], OSError]:
    return dependencies >> resolved_path ^ FrozenList
"""
SCOPED_DATABASE: Final = """\
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path
from sqlite3 import Connection, DataError, Error, connect
from typing import Final, final
lazy from collections.abc import Generator

from std.capabilities import Capability, capability
from std.effect import Effect, Scope, entered
from std.result import catching
from std.stream import Stream, step, streamed
lazy from std.collections import OrderedCollection


@final
class Database: ...


db: Final = capability(Database, Connection)


@contextmanager
def database(path: Path) -> Generator[Connection]:
    with closing(connect(path)) as connection:
        yield connection


def acquire(path: Path) -> Effect[Connection, Error, Scope]:
    return entered(partial(database, path), catching=Error)


@catching(Error)
def count_rows(connection: Connection) -> int:
    match connection.execute("SELECT count(*) FROM items").fetchall():
        case [(int(count),)]:
            return count
        case _:
            message = "expected a count"
            raise DataError(message)


@step
def summary(_: Path) -> Effect[int, Error, Capability[Connection, Database]]:
    return db >> count_rows


def publish(count: int) -> str:
    return f"{count} items"


read_summary: Final = db[acquire](summary)


def report(path: Path) -> Effect[str, Error]:
    return path >> read_summary >> publish


@catching(Error)
def contains(connection: Connection, *, item: int) -> bool:
    query = "SELECT 1 FROM items WHERE id = ?"
    return connection.execute(query, (item,)).fetchone() is not None


@step
def exists(item: int) -> Effect[bool, Error, Capability[Connection, Database]]:
    return db >> partial(contains, item=item)


def rows(path: Path, *, ids: OrderedCollection[int]) -> Stream[bool, Error]:
    during = db.built_by(acquire(path))
    return during(streamed(ids) >> exists)
"""
MANAGED: Final = """\
from typing import Final
lazy from collections.abc import Callable

from std.capabilities import Capability, capability
from std.effect import Effect, Steps, do
from std.record import record


@record
class Connection:
    port: int


key: Final = capability(Connection)


@do
def work() -> Steps[int, OSError, Capability[Connection, Connection]]:
    connection = yield from key
    return connection.port


def served(
    acquire: Callable[[int], Connection],
    release: Callable[[Connection], None],
    *,
    port: int,
) -> Effect[int, OSError]:
    return key.managed(acquire, release)(port)(work())
"""

EMITTED_VALUES: Final = """\
lazy from collections.abc import Callable, Iterable


def display(values: Iterable[int], *, emit: Callable[[int], None]) -> None:
    for value in values:
        emit(value)
"""
ORDERED_ARGUMENTS: Final = """\
from std.collections import FrozenList, OrderedMapping, OrderedSequence


def totals(
    labels: OrderedSequence[str],
    *,
    counts: OrderedMapping[str, int],
) -> OrderedSequence[int]:
    return FrozenList.of(counts.get(name, 0) for name in labels)
"""
COMPOSED_COMMANDS: Final = """\
from std.command import Argv, CommandFailed, Finished, command
from std.result import Result
from std.runtime import run


def arguments(base: Finished) -> Argv:
    return Argv("git", "log", f"{base.stdout.strip()}..HEAD")


def history(resolve: Argv) -> Result[Finished, OSError | CommandFailed]:
    return resolve >> command >> arguments >> command > run
"""
CHECKED_JSON: Final = """\
from typing import Final

from std.codec import Json, Utf8, decode
from std.collections import FrozenList
from std.command import Argv, Exited, executed
from std.result import Err, Ok, Result
from std.runtime import run
from std.schema import Malformed


def checked_stdout(done: Exited) -> Result[bytes, Exited]:
    if done.status:
        return Err(done)
    return Ok(done.stdout)


listing: Final = decode(Utf8) >> decode(Json(FrozenList[str]))


def names(argv: Argv) -> Result[FrozenList[str], Exited | Malformed | OSError]:
    return argv >> executed >> checked_stdout >> listing > run
"""
