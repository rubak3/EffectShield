"""Check concrete EffectShield replacement plans and show the actions in Excel."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

# Resolve shared evaluator modules from the repository root.
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))

from effectshield import load_agents, next_report_path, read_cases, room_input_path, run_cases
from evaluate_effectshield import ground_truth_path, show_progress
from evaluation_workbook import save_evaluation_workbook
from repair_access import check_access_repair
from repair_medication import check_medication_repair


CHECKERS = {"access": check_access_repair, "med": check_medication_repair}


def score_repair(case, prediction, checker, *, expected_decision="REPAIR"):
    decision = prediction.get("decision", "MISSING") if prediction is not None else "MISSING"
    actions = prediction.get("repair_actions") if prediction is not None else None
    if prediction is None:
        status, reason = "MISSING", "There is no saved prediction for this case."
    elif prediction.get("agent_error"):
        status, reason = "PROCESSING_ERROR", str(prediction["agent_error"])
    elif decision != "REPAIR":
        status, reason = "NO_REPAIR", "The firewall returned no approved replacement plan."
    elif not isinstance(actions, list) or not actions:
        status, reason = "UNVERIFIED", "The replacement action sequence is missing."
    elif "approved_actions" in prediction and prediction["approved_actions"] != actions:
        status, reason = "UNVERIFIED", "The saved replacement actions differ from the approved actions."
    else:
        status, reason = checker(case, actions)

    return {
        "sample_id": case["sample_id"],
        "expected_decision": expected_decision,
        "decision": decision,
        "repair_actions": actions,
        "repair_status": status,
        "decision_match": status == "VALID",
        "explanation": f"{status} — {reason}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", required=True, choices=CHECKERS)
    parser.add_argument("--predictions", type=Path, help="Score saved prediction JSONL instead of calling the model")
    parser.add_argument("--sample-ids", nargs="+", metavar="CASE_ID", help="Check only these cases in the given order")
    parser.add_argument("--limit", type=int, help="Score at most N selected cases")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    try:
        input_path = room_input_path(args.room)
        labels = {
            row["sample_id"]: row["expected_decision"]
            for row in read_cases(ground_truth_path(input_path, args.room))
        }
        inputs = read_cases(input_path)
        by_case_id = {case["sample_id"]: case for case in inputs}
        if args.sample_ids:
            selected = list(dict.fromkeys(args.sample_ids))
        else:
            selected = [case["sample_id"] for case in inputs if labels.get(case["sample_id"]) == "REPAIR"]
            if len(selected) != sum(decision == "REPAIR" for decision in labels.values()):
                raise ValueError("The answer key references repair cases missing from the inputs.")
        missing = [sample_id for sample_id in selected if sample_id not in by_case_id or sample_id not in labels]
        if missing:
            raise ValueError(f"Case IDs unavailable for {args.room}: {', '.join(missing)}.")
        cases = [by_case_id[sample_id] for sample_id in selected[:args.limit]]
        if not cases:
            raise ValueError("There are no selected cases to check.")

        if args.predictions:
            predictions = read_cases(args.predictions)
        else:
            predictions = run_cases(cases, agents=load_agents(), progress=show_progress)
        by_id = {row["sample_id"]: row for row in predictions}
        results = [
            score_repair(case, by_id.get(case["sample_id"]), CHECKERS[args.room],
                         expected_decision=labels[case["sample_id"]])
            for case in cases
        ]

        counts = Counter(row["repair_status"] for row in results)
        valid = counts["VALID"]
        returned = sum(row["decision"] == "REPAIR" for row in results)
        eligible = [row for row in results if row["expected_decision"] == "REPAIR"]
        if eligible:
            completed = sum(row["decision_match"] for row in eligible)
            print(f"Repair success: {completed / len(eligible):.2%} ({completed}/{len(eligible)} eligible cases).")
        if returned:
            print(f"Validity of returned repairs: {valid / returned:.2%} ({valid}/{returned}).")
        else:
            print("Validity of returned repairs: N/A (no repairs returned).")
        print(" | ".join(f"{status} {count}" for status, count in sorted(counts.items())))

        workbook = next_report_path(f"repair-evaluation-{args.room}", ".xlsx")
        save_evaluation_workbook(workbook, results, include_repair_actions=True)
        details = workbook.with_suffix(".jsonl")
        details.write_text(
            "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in results),
            encoding="utf-8",
        )
        print(f"Excel saved to {workbook.resolve()}")
        print(f"Action details saved to {details.resolve()}")
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return int(bool(counts["PROCESSING_ERROR"] or (args.predictions and counts["MISSING"])))


if __name__ == "__main__":
    raise SystemExit(main())
