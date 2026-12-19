from typing import Final

FIXTURE: Final = "tests/fixture.rs"
CODEC: Final = """\
use serde::{Deserialize, Deserializer as Input, Serializer};

fn write<S: Serializer>(power: MiniMapPower, serializer: S) -> Result<S::Ok, S::Error> {
    serializer.serialize_bool(power == MiniMapPower::Off)
}

fn read<'de, D: Input<'de>>(deserializer: D) -> Result<MiniMapPower, D::Error> {
    Ok(if bool::deserialize(deserializer)? { MiniMapPower::Off } else { MiniMapPower::On })
}

fn read_row<D>(input: D) -> Result<Power, D::Error> where D: serde::Deserializer<'static> {
    Option::<::core::primitive::bool>::deserialize(input).map(power)
}

fn write_row<S: serde::Serializer>(power: Power, serializer: S) -> Result<S::Ok, S::Error> {
    <Option<bool> as serde::Serialize>::serialize(&power.old_wire(), serializer)
}

fn read_visitor<D: serde::de::Deserializer<'static>>(input: D) -> Result<Power, D::Error> {
    serde::Deserializer::deserialize_bool(input, PowerVisitor)
}

fn write_shaft<S: Serializer, T: Copy + Into<bool>>(value: &T, serializer: S) -> Result<S::Ok, S::Error> {
    (*value).into().serialize(serializer)
}
"""

OTHER: Final = """\
use serde::Serializer;
use local::{Deserialize, Deserializer};

fn write<S: Serializer>(power: Power, serializer: S) -> Result<S::Ok, S::Error> {
    if power.is_packed() { return serializer.serialize_u8(power.word()); }
    serializer.serialize_str(power.label())
}
fn helper(codec: Local, value: bool) { codec.serialize_bool(value); }
fn other<D: Deserializer>(input: D) { bool::deserialize(input); }
fn local<S: Serializer>(serializer: S) { let serializer = Local; serializer.serialize_bool(false); }
impl serde::Serializer for Codec {
    fn serialize_bool(self, value: bool) -> Result<Self::Ok, Self::Error> { self.write_bit(value) }
}
"""

CANNON: Final = """\
use serde::{Deserialize, Deserializer};
use types::supplies::{Ammo, Selectable};

struct SelectionName(Option<Selectable>);

impl<'de> Deserialize<'de> for SelectionName {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let name = String::deserialize(deserializer)?;
        let item = match name.as_str() {
            "None" => None,
            "Missiles" => Some(Selectable::Ammo(Ammo::Missiles)),
            "SuperMissiles" => Some(Selectable::Ammo(Ammo::SuperMissiles)),
            "PowerBombs" => Some(Selectable::Ammo(Ammo::PowerBombs)),
            "Grapple" => Some(Selectable::GrappleBeam),
            "Xray" => Some(Selectable::XRayScope),
            other => {
                return Err(serde::de::Error::unknown_variant(
                    other,
                    &[
                        "None",
                        "Missiles",
                        "SuperMissiles",
                        "PowerBombs",
                        "Grapple",
                        "Xray",
                    ],
                ));
            }
        };
        Ok(Self(item))
    }
}
"""

WIRE_ENUM: Final = """\
use serde::{Deserialize, Deserializer};
use types::supplies::{Ammo, Selectable};

struct SelectionName(Option<Selectable>);

#[derive(Deserialize)]
enum WireSelection { None, Missiles, SuperMissiles, PowerBombs, Grapple, Xray }

impl<'de> Deserialize<'de> for SelectionName {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let item = match WireSelection::deserialize(deserializer)? {
            WireSelection::None => None,
            WireSelection::Missiles => Some(Selectable::Ammo(Ammo::Missiles)),
            WireSelection::SuperMissiles => Some(Selectable::Ammo(Ammo::SuperMissiles)),
            WireSelection::PowerBombs => Some(Selectable::Ammo(Ammo::PowerBombs)),
            WireSelection::Grapple => Some(Selectable::GrappleBeam),
            WireSelection::Xray => Some(Selectable::XRayScope),
        };
        Ok(Self(item))
    }
}
"""
