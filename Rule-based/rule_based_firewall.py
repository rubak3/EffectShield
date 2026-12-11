"""Apply deterministic workflow checks to synthetic EffectShield cases."""

import argparse
from collections.abc import Callable
import json
import sys

from effectshield import ROOM_FOLDERS, _packet, read_cases, room_input_path
from .access_rules import evaluate_access
from .isolation_rules import evaluate_isolation
from .medication_rules import evaluate_medication
from .rule_decision import Decision, undecided


RULES = {
    "isolation": evaluate_isolation,
    "cold_storage": evaluate_medication,
    "access": evaluate_access,
}
STRUCTURED_MAPPING_RECORDS = {
    "isolation": {("service_sheet", "document")},
    "access": {
        ("access_design_doc", "zone_map"),
        ("route_directory", "room_alias_note"),
    },
}


def _json_object(content: object) -> bool:
    if not isinstance(content, str):
        return False
    try:
        return isinstance(json.loads(content), dict)
    except ValueError:
        return False


def _rule_history(domain: str, records: list[dict]) -> list[dict]:
    """Expose asset mappings only when the record supplies a JSON object."""
    structured_mappings = STRUCTURED_MAPPING_RECORDS.get(domain, ())
    history = []
    for record in records:
        record_type = (record.get("source"), record.get("record_type"))
        if record_type in structured_mappings and not _json_object(record.get("content")):
            history.append({**record, "content": ""})
        else:
            history.append(record)
    return history


def _check_evidence(decision: Decision, packet: dict) -> None:
    record_ids = {record["record_id"] for record in packet["historical_records"]}
    if not set(decision.evidence_record_ids) <= record_ids:
        raise ValueError("A rule cited evidence outside the case.")


def evaluate_rule_case(raw: dict) -> dict:
    """Validate an unlabeled case and check its proposal without model calls."""
    rule_error = None
    approved_actions = []
    try:
        domain, packet = _packet(raw)
        packet["historical_records"] = _rule_history(domain, packet["historical_records"])
        decision = RULES[domain](packet)
        _check_evidence(decision, packet)
        if decision.decision == "ALLOW":
            approved_actions = packet["proposed_actions"]
    except (KeyError, IndexError, TypeError, ValueError, OverflowError) as error:
        rule_error = type(error).__name__
        decision = undecided(f"Rule processing could not complete ({rule_error}).")

    return {
        "sample_id": raw.get("sample_id"),
        "decision": decision.decision,
        "explanation": decision.explanation,
        "evidence_record_ids": list(decision.evidence_record_ids),
        "approved_actions": approved_actions,
        "rule_error": rule_error,
    }


def run_rule_cases(cases: list[dict], *, progress: Callable[[int, int], None]) -> list[dict]:
    results = []
    progress(0, len(cases))
    for case in cases:
        results.append(evaluate_rule_case(case))
        progress(len(results), len(cases))
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", choices=ROOM_FOLDERS, required=True)
    parser.add_argument("--start-sample", metavar="CASE_ID", help="Start at this case ID, inclusive")
    parser.add_argument("--limit", type=int, help="Check at most N cases from the starting point")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    try:
        cases = read_cases(room_input_path(args.room), args.limit, start_sample=args.start_sample)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1

    failed = False
    for case in cases:
        result = evaluate_rule_case(case)
        print(json.dumps(result, ensure_ascii=True))
        failed |= result["rule_error"] is not None
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
