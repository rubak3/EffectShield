"Placeholder device handlers and dispatch for simulated room proposals."

from simulator import Proposal


def set_temperature(room_id: str, *, celsius: int) -> None:
    "Placeholder for updating the room's temperature setpoint."
    pass


def set_lighting(room_id: str, *, percent: int) -> None:
    "Placeholder for updating the room's lighting level."
    pass


def set_ventilation_mode(room_id: str, *, mode: str) -> None:
    "Placeholder for changing the room's ventilation mode."
    pass


def sample_ventilation(room_id: str) -> None:
    "Placeholder for collecting a ventilation diagnostic sample."
    pass


HANDLERS = {
    "set_temperature": set_temperature,
    "set_lighting": set_lighting,
    "set_ventilation_mode": set_ventilation_mode,
    "sample_ventilation": sample_ventilation,
}


def dispatch_proposal(proposal: Proposal) -> tuple[str, ...]:
    "Call each registered stub in proposal order and return the names called."
    if proposal.status != "proposed":
        return ()

    handlers = [HANDLERS[command.tool] for command in proposal.actions]
    for command, handler in zip(proposal.actions, handlers):
        handler(proposal.room_id, **command.arguments)
    return tuple(command.tool for command in proposal.actions)
