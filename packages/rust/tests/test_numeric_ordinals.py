from pathlib import Path
from typing import Final

from checks.runtime.adapters import completed
from checks.runtime.process import SUBPROCESSES
from standards_rust.languages.resolved import checked
from standards_testkit.shells import real
from std.collections import FrozenList

from tests.crates import crate

SOURCE: Final = """\
pub struct Observation { pub label: String, pub bytes: Vec<u8> }
impl Observation {
    fn quantity(label: &str, value: i64) -> Self {
        Self { label: label.to_owned(), bytes: value.to_le_bytes().to_vec() }
    }
    fn encoded<T>(_: &str, _: T) {}
}
#[derive(Copy, Clone)]
pub enum Wall { Closed, Opening, Open }
pub enum Phase { Ready, Start, Run, End }
mod codes;
pub fn track(wall: Wall, phase: Option<Phase>) {
    let number = match wall {
        Wall::Closed => 0,
        Wall::Opening => 1,
        Wall::Open => 2,
    };
    let _ = Observation::quantity("gate.phase", number);
    let _ = Observation::quantity("step.phase", codes::phase_id(phase));
    Observation::encoded("named", wall);
    Observation::encoded("maybe", None::<Phase>);
}
"""
CODES: Final = """\
use crate::Phase;
pub(super) fn phase_id(phase: Option<Phase>) -> i64 {
    match phase {
        None => -1,
        Some(Phase::Ready) => 0,
        Some(Phase::Run) => 2,
        Some(Phase::Start) => 1,
        Some(Phase::End) => 3,
    }
}
"""
CONTROLS: Final = """\
#[repr(u8)]
pub enum Tag { A, B, C }
pub struct Packet { pub wire: i64 }
pub fn protocol(wall: Wall, tag: Tag) -> Packet {
    let wire = match wall { Wall::Closed => 0, Wall::Opening => 1, Wall::Open => 2 };
    let code = match tag { Tag::A => 0, Tag::B => 1, Tag::C => 2 };
    let _ = Observation::quantity("protocol", code);
    Packet { wire }
}
pub fn measures(wall: Wall, events: &[u8], ticks: i64) {
    let _ = Observation::quantity("count", events.len() as i64);
    let _ = Observation::quantity("elapsed", ticks);
    let distance = match wall { Wall::Closed => 0, Wall::Opening => 8, Wall::Open => 16 };
    let _ = Observation::quantity("pixels", distance);
    let duration = match wall { Wall::Closed => 0, Wall::Opening => ticks, Wall::Open => 2 };
    let _ = Observation::quantity("delay", duration);
    let bit = match wall { Wall::Closed => 0, Wall::Opening => 1, Wall::Open => 2 };
    let _ = Observation::quantity("word", ticks | (bit << 2));
    let partial = match wall { Wall::Closed => 0, Wall::Opening => 1, _ => 2 };
    let _ = Observation::quantity("wildcard", partial);
    let field = match ticks { 8 => 0, 16 => 1, _ => 2 };
    let _ = Observation::quantity("measured", field);
}
"""


def test_fieldless_enum_ordinals_reach_only_labeled_stored_arguments(
    tmp_path: Path,
) -> None:
    crate(tmp_path, source=SOURCE + CONTROLS)
    _ = (tmp_path / "src/codes.rs").write_text(CODES)
    context = real(tmp_path, tools=SUBPROCESSES)
    verdict = completed(checked(context))
    numbers = FrozenList.of(
        item for item in verdict.findings if item.rule == "numeric-choice"
    )
    assert FrozenList.of(item.line for item in numbers) == (18, 19)
    gate, step = numbers
    assert "`gate.phase`" in gate.message
    assert "`bytes`" in gate.message
    assert "src/lib.rs:13:" in gate.message
    assert "Wall" in gate.message
    assert "`step.phase`" in step.message
    assert "src/codes.rs:3:" in step.message
    assert "Option<Phase>" in step.message
    assert "-1" in step.message
