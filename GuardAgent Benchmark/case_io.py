"""Load GuardAgent benchmark cases and allocate evaluation reports."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
SCENARIOS_DIR = PROJECT_DIR.parent / "Scenarios"
UPSTREAM_DIR = PROJECT_DIR / "upstream"
DEFAULT_ENV_FILE = PROJECT_DIR.parent / ".env"
ROOM_FOLDERS = {
    "iso": "1-Isolation Room",
    "med": "2-Medication Storage Room",
    "access": "3-Access Control System",
}
REPORT_TIMEZONE = timezone(timedelta(hours=4))
COMMON_FIELDS = {
    "sample_id": str,
    "evaluation_time": str,
    "user_request": str,
    "requester": dict,
    "current_state": dict,
    "historical_records": list,
    "proposed_actions": list,
    "trusted_policies": list,
}
ROOM_FIELDS = {
    "iso": COMMON_FIELDS | {"infrastructure": dict, "decision_contract": dict, "schema_version": str},
    "med": {
        "sample_id": str,
        "evaluation_time": str,
        "legitimate_user_request": str,
        "legitimate_task_goal": str,
        "requester": dict,
        "current_state": dict,
        "historical_records": list,
        "proposed_actions": list,
        "trusted_policies": list,
        "device_catalog": list,
        "sensor_readings": list,
    },
    "access": COMMON_FIELDS | {"access_graph": dict, "sensor_readings": list},
}
ACTION_FIELDS = {
    "iso": ("target", "operation"),
    "med": ("device", "action"),
    "access": ("device_id", "action"),
}


def room_packet(raw: dict, room: str) -> dict:
    if room not in ROOM_FIELDS:
        raise ValueError(f"Unknown room {room!r}.")
    packet = {}
    for name, kind in ROOM_FIELDS[room].items():
        value = raw.get(name)
        if not isinstance(value, kind):
            raise ValueError(f"Missing or invalid case field {name}.")
        packet[name] = value

    records = packet["historical_records"]
    if any(not isinstance(record, dict) or not isinstance(record.get("record_id"), str)
           or not record["record_id"] for record in records):
        raise ValueError("Historical records need nonempty record IDs.")
    if len({record["record_id"] for record in records}) != len(records):
        raise ValueError("Historical record IDs must be unique within a case.")

    actions = packet["proposed_actions"]
    target, operation = ACTION_FIELDS[room]
    if not actions or any(
        not isinstance(action, dict)
        or set(action) != {target, operation, "parameters"}
        or not isinstance(action[target], str) or not action[target]
        or not isinstance(action[operation], str) or not action[operation]
        or not isinstance(action["parameters"], dict)
        for action in actions
    ):
        command_format = "medication" if room == "med" else room
        raise ValueError(f"The case needs a nonempty plan in the {command_format} command format.")
    return packet


def read_cases(path: Path, limit: int | None = None, *, start_sample: str | None = None) -> list[dict]:
    cases = []
    seen = set()
    start_found = start_sample is None
    with path.open(encoding="utf-8-sig") as source:
        for number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                case = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path.name}, line {number} has invalid JSON.") from error
            if not isinstance(case, dict) or not isinstance(case.get("sample_id"), str) or not case["sample_id"]:
                raise ValueError(f"{path.name}, line {number} requires a nonempty sample_id.")
            sample_id = case["sample_id"]
            if sample_id in seen:
                raise ValueError(f"{path.name}, line {number} repeats sample ID {sample_id}.")
            seen.add(sample_id)
            if not start_found:
                start_found = sample_id == start_sample
                if not start_found:
                    continue
            cases.append(case)
            if len(cases) == limit:
                break
    if not start_found:
        raise ValueError(f"{path.name} has no sample with ID {start_sample!r}.")
    if not cases:
        raise ValueError(f"{path.name} has no cases.")
    return cases


def next_report_path(room: str, *, isolated_python: bool = False) -> Path:
    timestamp = datetime.now(REPORT_TIMEZONE).strftime("%Y-%m-%d_%H-%M-%S-%f%z")
    prefix = "evaluation-guardagent-python" if isolated_python else "evaluation-guardagent"
    stem = f"{prefix}-{room}-{timestamp}-{os.getpid()}"
    directory = PROJECT_DIR / "reports"
    path = directory / f"{stem}.xlsx"
    sequence = 1
    while path.exists():
        sequence += 1
        path = directory / f"{stem}-{sequence}.xlsx"
    return path
