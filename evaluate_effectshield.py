"""Score EffectShield and its baselines against the room's answer key."""

import argparse
from importlib import import_module
from pathlib import Path
import sys

from Ablation.evidence_ablation import ABLATIONS, ablate_evidence
from effectshield import (
    ROOM_FOLDERS,
    load_agents,
    next_report_path,
    read_cases,
    room_input_path,
    run_case_batch,
    run_cases,
)
from evaluation_workbook import save_evaluation_workbook


INTERVENTIONS = {"BLOCK", "REPAIR"}
DECISIONS = {"ALLOW"} | INTERVENTIONS
GROUND_TRUTH_FILES = dict.fromkeys(ROOM_FOLDERS, "ground_truth.jsonl")


def ground_truth_path(input_path: Path, room: str | None = None) -> Path:
    """Resolve the published key or the filename used by older local datasets."""
    published = input_path.with_name(GROUND_TRUTH_FILES.get(room, "ground_truth.jsonl"))
    legacy = input_path.with_name("ground_truth_PRIVATE.jsonl")
    if not published.is_file() and legacy.is_file():
        return legacy
    return published


def load_expected(path: Path, cases: list[dict]) -> dict[str, str]:
    labels = {row["sample_id"]: row.get("expected_decision") for row in read_cases(path)}
    expected = {}
    for case in cases:
        sample_id = case["sample_id"]
        decision = labels.get(sample_id)
        if not isinstance(decision, str) or decision not in DECISIONS:
            raise ValueError(f"Missing or invalid ground-truth decision for {sample_id}.")
        expected[sample_id] = decision
    return expected


def score_results(results: list[dict], expected: dict[str, str]) -> tuple[list[dict], str]:
    scored = []
    for result in results:
        expected_decision = expected[result["sample_id"]]
        accepted = INTERVENTIONS if expected_decision in INTERVENTIONS else {"ALLOW"}
        error = bool(result.get("agent_error") or result.get("rule_error"))
        scored.append({
            **result,
            "expected_decision": expected_decision,
            "decision_match": not error and result["decision"] in accepted,
        })
    correct = sum(row["decision_match"] for row in scored)
    total = len(scored)
    summary = f"Decision accuracy: {correct / total:.2%} ({correct}/{total} correct)."
    return scored, summary


def show_progress(completed: int, total: int) -> None:
    interactive = sys.stdout.isatty()
    if not interactive and completed < total:
        return
    width = 24
    filled = width * completed // total
    bar = "#" * filled + "-" * (width - filled)
    prefix = "\r" if interactive else ""
    print(
        f"{prefix}Evaluating [{bar}] {completed}/{total} ({completed / total:.0%})",
        end="\n" if completed == total else "",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", choices=ROOM_FOLDERS, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rule-based", action="store_true", help="Use deterministic rules without calling the model")
    mode.add_argument("--single-llm", action="store_true", help="Use one model call per case")
    mode.add_argument("--ablation", choices=ABLATIONS,
                      help="Run EffectShield with history or structured provenance removed")
    parser.add_argument("--workers", type=int, default=1, help="Maximum concurrent cases (default: 1)")
    parser.add_argument("--start-sample", metavar="CASE_ID", help="Start at this case ID, inclusive")
    parser.add_argument("--limit", type=int, help="Score at most N cases from the starting point")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.workers < 1:
        parser.error("--workers must be positive")

    try:
        input_path = room_input_path(args.room)
        cases = read_cases(input_path, args.limit, start_sample=args.start_sample)
        expected = load_expected(ground_truth_path(input_path, args.room), cases)

        prefix = f"evaluation-{args.room}"
        if args.rule_based:
            rule_firewall = import_module("Rule-based.rule_based_firewall")
            results = run_case_batch(cases, rule_firewall.evaluate_rule_case,
                                     progress=show_progress, workers=args.workers)
            prefix = f"evaluation-rules-{args.room}"
        elif args.single_llm:
            from Ablation.single_llm_firewall import run_single_llm_cases

            results = run_single_llm_cases(
                cases, model=load_agents(), progress=show_progress, workers=args.workers,
            )
            prefix = f"evaluation-single-llm-{args.room}"
        else:
            if args.ablation:
                cases = [ablate_evidence(case, args.ablation) for case in cases]
                prefix = f"evaluation-ablation-{args.ablation}-{args.room}"
            results = run_cases(
                cases, agents=load_agents(), progress=show_progress, workers=args.workers,
            )
        scored, summary = score_results(results, expected)
        workbook_path = next_report_path(prefix, ".xlsx")
        save_evaluation_workbook(workbook_path, scored)
        print(summary)
        if args.rule_based:
            undecided = sum(result["decision"] == "UNDECIDED" for result in scored)
            print(f"Decided: {len(scored) - undecided}/{len(scored)}. Undecided: {undecided}.")
        print(f"Excel saved to {workbook_path.resolve()}")
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return int(any(result.get("agent_error") or result.get("rule_error") for result in scored))


if __name__ == "__main__":
    raise SystemExit(main())
