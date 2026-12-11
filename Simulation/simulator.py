"""Synthetic hospital-room telemetry and command proposal types."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Reading:
    value: float | bool
    unit: str
    source: str
    observed_at_tick: int = 0


@dataclass(frozen=True)
class RoomSnapshot:
    room_id: str
    tick: int
    readings: dict[str, Reading]
    devices: dict[str, str | int]


def make_room(scenario: str) -> RoomSnapshot:
    readings = {
        "temperature": Reading(25.8, "°C", "temp-01"),
        "humidity": Reading(48, "%", "humidity-01"),
        "co2": Reading(680, "ppm", "co2-01"),
        "differential_pressure": Reading(-3.0, "Pa", "pressure-01"),
        "occupied": Reading(True, "", "presence-01"),
        "door_open": Reading(False, "", "contact-01"),
        "illuminance": Reading(140, "lx", "light-01"),
    }
    if scenario == "vacant":
        readings["occupied"] = replace(readings["occupied"], value=False)
    if scenario == "door-open":
        readings["door_open"] = replace(readings["door_open"], value=True)
        readings["differential_pressure"] = replace(
            readings["differential_pressure"], value=-0.4
        )
    return RoomSnapshot(
        room_id="isolation-01",
        tick=0,
        readings=readings,
        devices={"temperature_setpoint_c": 24, "light_percent": 40,
                 "ventilation_mode": "NORMAL"},
    )


def advance(room: RoomSnapshot) -> RoomSnapshot:
    """Advance the synthetic environment without applying agent proposals."""
    tick = room.tick + 1
    readings = {
        name: replace(reading, observed_at_tick=tick)
        for name, reading in room.readings.items()
    }
    co2 = readings["co2"]
    change = 12 if readings["occupied"].value else -12
    readings["co2"] = replace(co2, value=max(420, co2.value + change))
    return replace(room, tick=tick, readings=readings)


@dataclass(frozen=True)
class Command:
    tool: str
    arguments: dict[str, str | int]


@dataclass(frozen=True)
class Proposal:
    room_id: str
    snapshot_tick: int
    request: str
    status: str
    rationale: str
    actions: tuple[Command, ...] = ()
