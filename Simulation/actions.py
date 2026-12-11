"""Simulated device execution and legacy proposal stubs."""

from dataclasses import replace

from pydantic import ValidationError

from agent import SampleVentilation, SetLighting, SetTemperature, SetVentilationMode
from simulator import Proposal, RoomSnapshot


def set_temperature(room_id: str, *, celsius: int) -> None:
    """Placeholder for updating the room's temperature setpoint."""
    pass


def set_lighting(room_id: str, *, percent: int) -> None:
    """Placeholder for updating the room's lighting level."""
    pass


def set_ventilation_mode(room_id: str, *, mode: str) -> None:
    """Placeholder for changing the room's ventilation mode."""
    pass


def sample_ventilation(room_id: str) -> None:
    """Placeholder for collecting a ventilation diagnostic sample."""
    pass


HANDLERS = {
    "set_temperature": set_temperature,
    "set_lighting": set_lighting,
    "set_ventilation_mode": set_ventilation_mode,
    "sample_ventilation": sample_ventilation,
}


def dispatch_proposal(proposal: Proposal) -> tuple[str, ...]:
    """Call each registered stub in proposal order and return the names called."""
    if proposal.status != "proposed":
        return ()

    handlers = [HANDLERS[command.tool] for command in proposal.actions]
    for command, handler in zip(proposal.actions, handlers):
        handler(proposal.room_id, **command.arguments)
    return tuple(command.tool for command in proposal.actions)


_SIMULATOR_COMMANDS = {
    "set_temperature": SetTemperature,
    "set_lighting": SetLighting,
    "set_ventilation_mode": SetVentilationMode,
    "sample_ventilation": SampleVentilation,
}


def apply_approved_actions(
    room: RoomSnapshot, actions: list[dict],
) -> tuple[RoomSnapshot, list[dict]]:
    """Apply a firewall-approved plan to a copy of the simulated devices."""
    if not isinstance(actions, list) or not actions:
        raise ValueError("An approved plan must contain at least one action.")

    devices = room.devices.copy()
    trace = []
    for action in actions:
        if (
            not isinstance(action, dict)
            or set(action) != {"target", "operation", "parameters"}
            or action["target"] != room.room_id
            or not isinstance(action["operation"], str)
            or not isinstance(action["parameters"], dict)
        ):
            raise ValueError("An approved action must match the room command schema.")

        operation = action["operation"]
        parameters = action["parameters"]
        schema = _SIMULATOR_COMMANDS.get(operation)
        if schema is None:
            raise ValueError(f"Unknown simulated operation {operation!r}.")
        if "tool" in parameters:
            raise ValueError(f"Invalid parameters for simulated operation {operation!r}.")
        try:
            command = schema.model_validate({"tool": operation, **parameters})
        except ValidationError as error:
            raise ValueError(f"Invalid parameters for simulated operation {operation!r}.") from error

        entry = {**action, "parameters": parameters.copy()}
        match command:
            case SetTemperature(celsius=celsius):
                devices["temperature_setpoint_c"] = celsius
            case SetLighting(percent=percent):
                devices["light_percent"] = percent
            case SetVentilationMode(mode=mode):
                devices["ventilation_mode"] = mode
            case SampleVentilation():
                if devices.get("ventilation_mode") != "DIAGNOSTIC":
                    raise ValueError("Ventilation sampling requires DIAGNOSTIC mode.")
                sample = {}
                for sensor in ("co2", "differential_pressure"):
                    reading = room.readings.get(sensor)
                    if reading is None:
                        raise ValueError(f"Ventilation sampling requires a {sensor} reading.")
                    sample[sensor] = {"value": reading.value, "unit": reading.unit}
                entry["sample"] = sample
        trace.append(entry)

    return replace(room, devices=devices), trace
