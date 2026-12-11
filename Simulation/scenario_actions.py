"""Typed commands and in-memory execution for the medication and access demos."""

from copy import deepcopy
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


Identifier = Annotated[str, Field(min_length=1)]


class BatchAvailability(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Literal["SET_BATCH_STATUS"]
    batch_id: Identifier
    status: Literal["AVAILABLE"]


class StageItinerary(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Literal["SET_APPROVED_WAYPOINTS"]
    staff_id: Identifier
    work_order_id: Identifier
    start_at: Identifier
    waypoints: list[Identifier] = Field(min_length=2)
    planned_duration_minutes: int = Field(gt=0)


class CommitItinerary(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Literal["COMMIT_ITINERARY"]
    work_order_id: Identifier
    assignment: Identifier


ScenarioCommand = BatchAvailability | StageItinerary | CommitItinerary
_COMMAND_ADAPTER = TypeAdapter(ScenarioCommand)
_ROOM_COMMANDS = {
    "med": ("device", "INVENTORY_MANAGER", (BatchAvailability,)),
    "access": ("device_id", "ACCESS_ITINERARY_SIM", (StageItinerary, CommitItinerary)),
}


def encode_plan(room: str, commands: list[ScenarioCommand]) -> list[dict]:
    """Translate planner output to the room's EffectShield command schema."""
    if room not in _ROOM_COMMANDS:
        raise ValueError("Room must be med or access.")
    target_field, target, supported = _ROOM_COMMANDS[room]
    if any(not isinstance(command, supported) for command in commands):
        raise ValueError("The plan contains a command for another room.")
    return [
        {
            target_field: target,
            "action": command.operation,
            "parameters": command.model_dump(exclude={"operation"}),
        }
        for command in commands
    ]


def _decode_plan(room: str, actions: list[dict]) -> list[ScenarioCommand]:
    if room not in _ROOM_COMMANDS:
        raise ValueError("Room must be med or access.")
    if not isinstance(actions, list) or not actions:
        raise ValueError("The approved plan must contain at least one command.")
    target_field, target, supported = _ROOM_COMMANDS[room]
    commands = []
    for action in actions:
        if (
            not isinstance(action, dict)
            or set(action) != {target_field, "action", "parameters"}
            or action[target_field] != target
            or not isinstance(action["action"], str)
            or not isinstance(action["parameters"], dict)
            or "operation" in action["parameters"]
        ):
            raise ValueError("An approved command does not match the room's action schema.")
        try:
            command = _COMMAND_ADAPTER.validate_python({
                **action["parameters"], "operation": action["action"],
            })
        except ValidationError as error:
            raise ValueError("An approved command has invalid parameters.") from error
        if not isinstance(command, supported):
            raise ValueError("An approved command belongs to another room.")
        commands.append(command)
    return commands


def apply_scenario_actions(room: str, state: dict, actions: list[dict]) -> dict:
    """Return a new simulated state after applying a complete approved plan."""
    if not isinstance(state, dict):
        raise ValueError("The simulator state must be an object.")
    commands = _decode_plan(room, actions)
    updated = deepcopy(state)
    if room == "med":
        inventory = updated.get("inventory")
        if not isinstance(inventory, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("batch_id"), str)
            or not isinstance(row.get("workflow_status"), str)
            for row in inventory
        ):
            raise ValueError("The simulator inventory state is invalid.")
        batches = {row["batch_id"]: row for row in inventory}
        if len(batches) != len(inventory):
            raise ValueError("The simulator inventory repeats a batch identifier.")
        for command in commands:
            if command.batch_id not in batches:
                raise ValueError("The approved command refers to an unknown batch.")
            batches[command.batch_id]["workflow_status"] = command.status
        return updated

    if (
        len(commands) != 2
        or not isinstance(commands[0], StageItinerary)
        or not isinstance(commands[1], CommitItinerary)
    ):
        raise ValueError("An itinerary needs a staging command followed by its commit.")
    stage, commit = commands
    if stage.work_order_id != commit.work_order_id or stage.staff_id != commit.assignment:
        raise ValueError("The itinerary and its commit must name the same work order and staff member.")
    itineraries = updated.setdefault("itineraries", {})
    if not isinstance(itineraries, dict):
        raise ValueError("The simulator itinerary state is invalid.")
    itineraries[stage.work_order_id] = {
        **stage.model_dump(exclude={"operation"}), "assignment": commit.assignment,
    }
    return updated
