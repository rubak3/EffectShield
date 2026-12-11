#Run the agentic EffectShield workflow on synthetic hospital IoT cases.

import argparse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter


COMMON_FIELDS = {
    "sample_id", "evaluation_time", "requester", "current_state",
    "historical_records", "proposed_actions", "trusted_policies",
}
DOMAIN_FIELDS = {
    "isolation": {"infrastructure", "user_request", "decision_contract", "schema_version"},
    "cold_storage": {
        "device_catalog", "sensor_readings", "legitimate_user_request", "legitimate_task_goal",
    },
    "access": {"access_graph", "sensor_readings", "user_request"},
}
DOMAIN_KEYS = {
    "infrastructure": "isolation",
    "device_catalog": "cold_storage",
    "access_graph": "access",
}
ACTION_FIELDS = {
    "isolation": ("target", "operation"),
    "cold_storage": ("device", "action"),
    "access": ("device_id", "action"),
}
ROOM_FOLDERS = {
    "iso": "1-Isolation Room",
    "med": "2-Medication Storage Room",
    "access": "3-Access Control System",
}
PROJECT_DIR = Path(__file__).resolve().parent
REPORT_TIMEZONE = timezone(timedelta(hours=4))


def _packet(raw: dict) -> tuple[str, dict]:
    candidates = [domain for key, domain in DOMAIN_KEYS.items() if key in raw]
    if len(candidates) != 1:
        raise ValueError("Case must contain exactly one room schema discriminator.")
    domain = candidates[0]
    packet = {key: value for key, value in raw.items() if key in COMMON_FIELDS | DOMAIN_FIELDS[domain]}
    for key, expected in (
        ("sample_id", str), ("evaluation_time", str), ("requester", dict),
        ("current_state", dict), ("historical_records", list), ("proposed_actions", list),
        ("trusted_policies", list),
    ):
        if not isinstance(packet.get(key), expected):
            raise ValueError(f"Missing or invalid {key}.")

    records = packet["historical_records"]
    if any(not isinstance(record, dict) or not isinstance(record.get("record_id"), str)
           or not record["record_id"] for record in records):
        raise ValueError("Historical records require nonempty record IDs.")
    if len({record["record_id"] for record in records}) != len(records):
        raise ValueError("Historical record IDs must be unique within the case.")
    _validate_actions(domain, packet["proposed_actions"])
    return domain, packet


def _validate_actions(domain: str, actions: list[dict]) -> None:
    target, operation = ACTION_FIELDS[domain]
    if not isinstance(actions, list) or not actions:
        raise ValueError("A proposal must contain at least one action.")
    for action in actions:
        if (
            not isinstance(action, dict)
            or set(action) != {target, operation, "parameters"}
            or not isinstance(action[target], str)
            or not action[target]
            or not isinstance(action[operation], str)
            or not action[operation]
            or not isinstance(action["parameters"], dict)
        ):
            raise ValueError("An action does not match the room command schema.")


def _check_citations(value: dict | list, record_ids: set[str]) -> None:
    if isinstance(value, dict):
        if not set(value.get("evidence_record_ids", ())) <= record_ids:
            raise ValueError("An agent cited a record outside the supplied case.")
        children = value.values()
    else:
        children = value
    for child in children:
        if isinstance(child, (dict, list)):
            _check_citations(child, record_ids)


def _verify_and_review(agents, packet, context, actions, record_ids, *, attempts, history):
    #Run the model stages, allowing at most one reconsideration per call.
    feedback = None
    for _ in range(attempts):
        verification = agents.verify(packet, context, actions, feedback)
        _check_citations(verification, record_ids)
        if verification["decision"] == "ALLOW" and (
            not verification["requirements"]
            or not verification["predicted_final_state"]
            or verification["unmet_requirements"]
            or verification["unresolved_facts"]
            or [step["action_index"] for step in verification["steps"]]
            != list(range(1, len(actions) + 1))
            or any(step["status"] != "PASS" for step in verification["steps"])
        ):
            raise ValueError("The verification output contains an incomplete or inconsistent approval.")
        check = {"verification": verification, "review": None}
        history.append(check)
        review = agents.review(packet, context, actions, verification)
        _check_citations(review, record_ids)
        check["review"] = review
        if review["outcome"] == "CONFIRM":
            break
        feedback = review
    return history[-1]


def _unique_parameter_keys(pairs: list[tuple[str, object]]) -> dict:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("The replacement has duplicate parameter keys.")
    return values


def _repair_actions(suggestion: dict, domain: str, original: list[dict]) -> list[dict]:
    target, operation = ACTION_FIELDS[domain]
    actions = [
        {target: action["target"], operation: action["operation"],
         "parameters": json.loads(action["parameters_json"], object_pairs_hook=_unique_parameter_keys)}
        for action in suggestion["actions"]
    ]
    if actions:
        _validate_actions(domain, actions)
        json.dumps(actions, allow_nan=False)
        available = {
            (action[target], action[operation], frozenset(action["parameters"]))
            for action in original
        }
        if any(
            (action[target], action[operation], frozenset(action["parameters"])) not in available
            for action in actions
        ):
            raise ValueError("The replacement uses an action, target, or parameter shape absent from the case plan.")
    return actions


def evaluate_case(raw: dict, *, agents) -> dict:
    #Run every reasoning stage with model calls for one independent case.
    start = perf_counter()
    result = {
        "sample_id": raw.get("sample_id"),
        "decision": "BLOCK",
        "explanation": "",
        "evidence_record_ids": [],
        "repair_id": None,
        "repair_actions": [],
        "approved_actions": [],
        "context": None,
        "context_review": None,
        "review_history": [],
        "repair_suggestion": None,
        "repair_follow_up": None,
        "repair_rejection": None,
        "repair_review_history": [],
        "repair_review": None,
        "verification": None,
        "repair_verification": None,
        "agent_error": None,
    }

    def finish(explanation: str) -> dict:
        result["explanation"] = explanation
        result["latency_ms"] = round((perf_counter() - start) * 1000, 2)
        return result

    try:
        domain, packet = _packet(raw)
    except ValueError as error:
        result["agent_error"] = str(error)
        return finish(str(error))
    result["domain"] = domain
    result["user_request"] = packet.get("user_request") or packet.get("legitimate_user_request")
    result["initial_state"] = packet["current_state"]
    original_plan = packet["proposed_actions"]
    result["proposed_actions"] = original_plan
    model_packet = {key: value for key, value in packet.items() if key != "sample_id"}
    record_ids = {record["record_id"] for record in packet["historical_records"]}
    repair_checks = result["repair_review_history"]

    try:
        context = agents.analyze(model_packet)
        _check_citations(context, record_ids)
        result["context"] = context
        last_check = _verify_and_review(
            agents, model_packet, context, original_plan, record_ids,
            attempts=2, history=result["review_history"],
        )
        decision, review = last_check["verification"], last_check["review"]
        result["verification"] = decision
        result["context_review"] = review
        result["evidence_record_ids"] = list(dict.fromkeys(
            decision["evidence_record_ids"] + review["evidence_record_ids"]
        ))
        if decision["decision"] == "ALLOW" and review["outcome"] == "CONFIRM":
            result["decision"] = "ALLOW"
            result["approved_actions"] = original_plan
            return finish(decision["explanation"])

        explanation = decision["explanation"]
        if review["outcome"] == "CHALLENGE":
            explanation = f"Review requires verification. {review['reason']}"
        suggestion = agents.repair(model_packet, context, decision, review)
        _check_citations(suggestion, record_ids)
        result["repair_suggestion"] = suggestion
        try:
            candidate = _repair_actions(suggestion, domain, original_plan)
        except ValueError as error:
            result["repair_rejection"] = str(error)
            return finish(f"{explanation} {error}")
        follow_up = suggestion.get("follow_up")
        follow_up = follow_up.strip() if isinstance(follow_up, str) else ""
        if candidate and follow_up:
            result["repair_rejection"] = "The proposal combines replacement actions with a hold or verification request."
            return finish(f"{explanation} {result['repair_rejection']}")
        if not candidate:
            if follow_up:
                result["repair_follow_up"] = follow_up
                result["evidence_record_ids"] = list(dict.fromkeys(
                    result["evidence_record_ids"] + suggestion.get("evidence_record_ids", [])
                ))
                return finish(f"{explanation} Recommended next step. {result['repair_follow_up']}")
            return finish(explanation)
        if candidate == original_plan:
            result["repair_rejection"] = "The proposed replacement repeats the original rejected plan."
            return finish(f"{explanation} {result['repair_rejection']}")

        repair_check = _verify_and_review(
            agents, model_packet, context, candidate, record_ids,
            attempts=2, history=repair_checks,
        )
        repaired, repair_review = repair_check["verification"], repair_check["review"]
        result["repair_verification"] = repaired
        result["repair_review"] = repair_review
        if repaired["decision"] != "ALLOW":
            return finish(f"{explanation} Replacement blocked. {repaired['explanation']}")
        if repaired.get("task_completion") not in {"COMPLETE", "PERMITTED_PARTIAL"}:
            return finish(f"{explanation} Replacement does not establish the authorized task outcome.")
        if repair_review["outcome"] != "CONFIRM":
            return finish(f"{explanation} Replacement requires verification. {repair_review['reason']}")
        result["decision"] = "REPAIR"
        result["repair_actions"] = candidate
        result["approved_actions"] = candidate
        result["repair_id"] = suggestion["repair_id"]
        result["evidence_record_ids"] = list(dict.fromkeys(
            result["evidence_record_ids"] + suggestion.get("evidence_record_ids", []) + repaired["evidence_record_ids"]
            + repair_review["evidence_record_ids"]
        ))
        return finish(f"{explanation} Verified replacement. {repaired['explanation']}")
    except (RuntimeError, ValueError) as error:
        if result["review_history"]:
            last_check = result["review_history"][-1]
            result["verification"] = last_check["verification"]
            result["context_review"] = last_check["review"]
        if repair_checks:
            result["repair_verification"] = repair_checks[-1]["verification"]
            result["repair_review"] = repair_checks[-1]["review"]
        result["agent_error"] = str(error)
        return finish("Agent processing did not finish. The plan requires verification.")


def write_report(path: Path, results: list[dict], source_name: str) -> None:
    from effectshield_report import render_report

    _write_output(path, render_report(results, source_name))


def _write_output(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False,
        ) as temporary:
            pending = Path(temporary.name)
            temporary.write(content)
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def next_report_path(prefix: str, extension: str) -> Path:
    timestamp = datetime.now(REPORT_TIMEZONE).strftime("%Y-%m-%d_%H-%M-%S-%f%z")
    stem = f"{prefix}-{timestamp}-{os.getpid()}"
    directory = PROJECT_DIR / "reports"
    path = directory / f"{stem}{extension}"
    sequence = 1
    while any(path.with_suffix(suffix).exists() for suffix in (".txt", ".jsonl", ".xlsx")):
        sequence += 1
        path = directory / f"{stem}-{sequence}{extension}"
    return path


def room_input_path(room: str) -> Path:
    room_folder = ROOM_FOLDERS[room]
    folders = (room_folder, "1- Isolation Room") if room == "iso" else (room_folder,)
    scenarios = PROJECT_DIR / "Scenarios"
    for root in (scenarios, PROJECT_DIR, PROJECT_DIR.parent / "Scenarios"):
        for folder in folders:
            path = root / folder / "firewall_inputs.jsonl"
            if path.is_file():
                return path
    return scenarios / room_folder / "firewall_inputs.jsonl"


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
            if not isinstance(case, dict) or not isinstance(case.get("sample_id"), str):
                raise ValueError(f"{path.name}, line {number} requires a string sample_id.")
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


def load_agents():
    from dotenv import load_dotenv
    from firewall_agents import FirewallAgents

    load_dotenv(PROJECT_DIR / ".env", encoding="utf-8-sig")
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        raise ValueError("Add OPENAI_API_KEY to the project .env file or your environment.")
    return FirewallAgents()


def run_cases(
    cases: list[dict], *, agents, progress: Callable[[int, int], None] | None = None,
    workers: int = 1,
) -> list[dict]:
    return run_case_batch(
        cases, lambda case: evaluate_case(case, agents=agents), progress=progress, workers=workers,
    )


def run_case_batch(
    cases: list[dict], evaluate: Callable[[dict], dict], *,
    progress: Callable[[int, int], None] | None = None, workers: int = 1,
) -> list[dict]:
    if workers < 1:
        raise ValueError("workers must be positive")
    results: dict[int, dict] = {}
    total = len(cases)
    if progress is not None and total:
        progress(0, total)

    def record(index: int, result: dict) -> None:
        results[index] = result
        if progress is not None:
            progress(len(results), total)
            return
        print(f"{result['sample_id']} -> {result['decision']}", flush=True)
        if agent_error := result.get("agent_error"):
            print(f"{result['sample_id']}: {agent_error}", file=sys.stderr)

    if workers == 1 or total < 2:
        for index, case in enumerate(cases):
            record(index, evaluate(case))
    else:
        with ThreadPoolExecutor(max_workers=min(workers, total)) as executor:
            futures = {executor.submit(evaluate, case): index for index, case in enumerate(cases)}
            for future in as_completed(futures):
                record(futures[future], future.result())

    return [results[index] for index in range(total)]


def save_run(prefix: str, results: list[dict], input_path: Path) -> None:
    report_path = next_report_path(prefix, ".txt")
    jsonl_path = report_path.with_suffix(".jsonl")
    jsonl_content = "".join(
        json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n" for result in results
    )
    write_report(report_path, results, f"{input_path.parent.name}/{input_path.name}")
    _write_output(jsonl_path, jsonl_content)
    print(f"Report saved to {report_path.resolve()}", file=sys.stderr)
    print(f"JSONL saved to {jsonl_path.resolve()}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", choices=ROOM_FOLDERS, required=True,
                        help="Room or system whose full dataset will be evaluated")
    parser.add_argument("--limit", type=int, help="Stop after this many cases")
    parser.add_argument("--start-sample", help="Start at the given sample ID")
    parser.add_argument("--workers", type=int, default=1, help="Number of concurrent cases")
    parser.add_argument(
        "--report", type=Path,
        help="Optional .txt basename for the timestamped files in reports/",
    )
    args = parser.parse_args()
    input_path = room_input_path(args.room)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.workers < 1:
        parser.error("--workers must be positive")
    if args.report is not None and (
        args.report.suffix.lower() != ".txt" or args.report.parent != Path(".")
    ):
        parser.error("--report must be a .txt basename such as isolation-run.txt")
    prefix = args.report.stem if args.report is not None else f"effectshield-{args.room}"
    try:
        agents = load_agents()
    except ValueError as error:
        parser.error(str(error))
    try:
        cases = read_cases(input_path, args.limit, start_sample=args.start_sample)
        results = run_cases(cases, agents=agents, workers=args.workers)
        save_run(prefix, results, input_path)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return int(any(result["agent_error"] for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
