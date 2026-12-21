from functools import partial
from pathlib import Path, PurePosixPath
from typing import Final

from standards_testkit.helpers import pin_files
from standards_testkit.runner import FakeLanguage, Loaders, loadable
from standards_testkit.worktrees import repository, tracked, write
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.effect import Effect, settled
from std.result import Err, Ok
from std.schema import Malformed

from checks.base.exceptions import RuleId
from checks.base.guidance import Guided, Topic
from checks.base.modules import module_name
from checks.plan.declaration import Context
from checks.plan.skills import (
    CoreSettings,
    Formatter,
    Linter,
    Profile,
    Teaching,
)

KEEP: Final = """\
id: keep
language: python
severity: error
note: "keep it short"
metadata:
  category: banned
  topic: naming
"""


UNTOPICED: Final = """\
id: untopiced
language: python
severity: error
note: "say what to do"
"""


CASES: Final = """\
id: keep
valid:
  - |
    short = 1
invalid:
  - |
    very_long_name = 1
  - |
    another_long_name = 2
"""


CHECKS: Final = '[[part]]\nlanguage = "python"\npath = "."\n'


SKILL_MD: Final = ".agents/skills/standards-python/SKILL.md"


EXAMPLES_MD: Final = ".agents/skills/standards-python/examples.md"


def rules_home(home: Path) -> str:
    write(
        home,
        files=FrozenOrderedDict.of({
            "rules/sgconfig.yml": "ruleDirs:\n  - rules\n",
            "rules/rules/keep.yml": KEEP,
            "rules/rules/drop.yml": KEEP.replace("keep", "drop"),
            "rules/rules/item.yml": KEEP.replace("keep", "item").replace(
                "error",
                "hint",
            ),
            "rules/rules/untopiced.yml": UNTOPICED,
            "rules/tests/keep-test.yml": CASES,
            "rules-core/sgconfig.yml": "ruleDirs:\n  - rules\n",
            "rules-core/rules/stay-pure.yml": KEEP.replace(
                "id: keep",
                "id: stay-pure",
            ).replace("naming", "imports"),
        }),
    )
    write(home, files=pin_files())
    return (home / "rules" / "sgconfig.yml").as_posix()


def teaching(_standards: str, *, config: str) -> Teaching:
    core = Path(config).parent.parent / "rules-core" / "sgconfig.yml"
    return Teaching(
        configs=FrozenList((config,)),
        core_configs=FrozenList((core.as_posix(),)),
        guided=FrozenOrderedDict.of({
            RuleId("PUR001"): Guided(
                note="keep the core pure",
                topic=Topic.LAYERS,
            ),
        }),
    )


def cores(root: Path, /, *, part: PurePosixPath) -> CoreSettings | None:
    source = part / "pyproject.toml"
    return (
        CoreSettings(
            part=part,
            source=source,
            modules=FrozenOrderedSet((module_name("app.core"),)),
            pure=FrozenList((module_name("yaml"),)),
        )
        if (root / source).is_file()
        else None
    )


def rust_teaching(_standards: str) -> Teaching:
    return Teaching(
        profiles=FrozenList((
            Profile(tool=Linter.CLIPPY, summary=FrozenList(("deny all",))),
        )),
    )


DROPPED: Final = '[[exception]]\npath = "**"\nrule = "drop"\nreason = "off"\n'


def skill_project(tmp_path: Path) -> Path:
    root = repository(tmp_path)
    _ = rules_home(tmp_path / "home")
    write(
        root,
        files=FrozenOrderedDict.of({
            "checks.toml": CHECKS,
            "pyproject.toml": "[project]\nname = 'app'\n",
            "exceptions.toml": DROPPED,
        }),
    )
    tracked(root)
    return root


def bracketed(
    _context: Context,
    /,
    *,
    path: PurePosixPath,
    text: str,
) -> Effect[str, Malformed]:
    shaped = text.replace(" = 1", " = (1)")
    return settled(Ok(shaped if path.name == "examples.md" else text))


def refused(
    _context: Context,
    /,
    *,
    path: PurePosixPath,
    text: str,
) -> Effect[str, Malformed]:
    failure = Malformed(message=f"{path} would not format ({len(text)})")
    return settled(Err(failure))


BRACKETED: Final = Formatter(
    pin="RUFF",
    configs=FrozenList(("pyproject.toml",)),
    format=bracketed,
)


def loaders(
    tmp_path: Path,
    *,
    formatter: Formatter | None = None,
) -> Loaders:
    config = (tmp_path / "home" / "rules" / "sgconfig.yml").as_posix()
    python = FakeLanguage(
        declared=FrozenList(),
        teaching=partial(teaching, config=config),
        cores=cores,
        formatter=formatter,
    )
    rust = FakeLanguage(
        declared=FrozenList(),
        language="rust",
        teaching=rust_teaching,
    )
    return FrozenOrderedDict((
        ("python", partial(loadable, python)),
        ("rust", partial(loadable, rust)),
    ))
