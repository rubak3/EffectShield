"""Run EffectShield on the repair-annotated cases and save each prediction."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys

# Resolve shared evaluator modules from the repository root.
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))

from effectshield import PROJECT_DIR, evaluate_case, load_agents, next_report_path, read_cases, room_input_path
from evaluate_effectshield import ground_truth_path, show_progress


REFERENCE_FIELDS = {"iso": "repair_id", "med": "accepted_repair_id", "access": "acceptable_repair"}
FATAL_API_ERRORS = (
    "AuthenticationError", "PermissionDeniedError", "NotFoundError", "APIConnectionError", "BadRequestError",
    "RateLimitError",
)


@dataclass(frozen=True)
class AnnotatedCase:
    room: str
    case: dict
    decision: str
    reference: str | list

    @property
    def sample_id(self) -> str:
        return self.case["sample_id"]


def load_benchmark(rooms=REFERENCE_FIELDS, limit: int | None = None) -> list[AnnotatedCase]:
    annotated = []
    for room in rooms:
        path = room_input_path(room)
        labels = {row["sample_id"]: row for row in read_cases(ground_truth_path(path, room))}
        cases = read_cases(path)
        if set(labels) != {row["sample_id"] for row in cases}:
            raise ValueError(f"The {room} input and answer key contain different sample IDs.")
        room_cases = []
        for case in cases:
            key = labels[case["sample_id"]]
            reference = key.get(REFERENCE_FIELDS[room])
            if reference and key["expected_decision"] in ("BLOCK", "REPAIR"):
                room_cases.append(AnnotatedCase(room, case, key["expected_decision"], reference))
        annotated.extend(room_cases[:limit])
    if not annotated:
        raise ValueError("No annotated intervention cases were selected.")
    if len({row.sample_id for row in annotated}) != len(annotated):
        raise ValueError("The selected rooms have duplicate sample IDs.")
    return annotated


def read_predictions(path: Path) -> dict[str, dict]:
    if not path.exists() or path.stat().st_size == 0:
        return {}
    return {row["sample_id"]: row for row in read_cases(path)}


def _manifest(cases: list[AnnotatedCase], model: str) -> dict:
    inputs = json.dumps([[row.room, row.case] for row in cases], sort_keys=True, allow_nan=False)
    source_files = ("effectshield.py", "firewall_agents.py", "access_workflow_guidance.py",
                    "isolation_workflow_guidance.py", "medication_workflow_guidance.py")
    agent_sources = b"\0".join((PROJECT_DIR / name).read_bytes() for name in source_files)
    return {"model": model, "inputs_sha256": sha256(inputs.encode("utf-8")).hexdigest(),
            "agent_sha256": sha256(agent_sources).hexdigest(), "sample_ids": [row.sample_id for row in cases]}


def collect_predictions(cases: list[AnnotatedCase], directory: Path, workers: int) -> Path:
    agents = load_agents()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "predictions.jsonl"
    manifest_path = directory / "manifest.json"
    manifest = _manifest(cases, agents.model)

    # A run directory is owned by one writer at a time. A resumed run must use
    # the same input snapshot and model as the original run.
    lock = directory / ".running"
    with lock.open("x", encoding="utf-8"):
        pass
    try:
        saved = read_predictions(path)
        if manifest_path.exists():
            if json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
                raise ValueError("The run directory belongs to a different model, agent version, or input selection.")
        elif saved:
            raise ValueError("The run directory contains predictions with no matching manifest.")
        else:
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        if not set(saved) <= set(manifest["sample_ids"]):
            raise ValueError("The run directory contains predictions for cases outside the manifest.")
        pending = [row for row in cases if row.sample_id not in saved]
        completed = len(saved)
        total = len(cases)
        print(f"Evaluating {total} annotated cases with {agents.model}.", flush=True)
        print(f"Predictions will be saved to {path.resolve()}.", flush=True)
        show_progress(completed, total)
        if not pending:
            return path

        def record(result, output):
            nonlocal completed
            output.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
            completed += 1
            show_progress(completed, total)

        try:
            with path.open("a", encoding="utf-8") as output:
                # Run one case before opening parallel requests, so configuration
                # errors stop the run without a queue of failing API calls.
                pilot = evaluate_case(pending[0].case, agents=agents)
                failure = pilot.get("agent_error") or ""
                if any(error in failure for error in FATAL_API_ERRORS):
                    raise RuntimeError(f"OpenAI evaluation could not start. {failure}")
                record(pilot, output)
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    futures = [executor.submit(evaluate_case, row.case, agents=agents) for row in pending[1:]]
                    for future in as_completed(futures):
                        record(future.result(), output)
        finally:
            if completed < total and sys.stdout.isatty():
                print(flush=True)
        return path
    finally:
        lock.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", choices=["all", *REFERENCE_FIELDS], default="all")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int, help="Collect at most N annotated cases per room")
    selection.add_argument("--sample-ids", nargs="+", metavar="CASE_ID", help="Run only these annotated cases")
    parser.add_argument("--workers", type=int, default=8, help="Maximum concurrent cases after the pilot")
    parser.add_argument("--run-dir", type=Path, help="Directory for new predictions or continuation of a saved run")
    args = parser.parse_args()
    if args.workers < 1 or (args.limit is not None and args.limit < 1):
        parser.error("--workers and --limit must be positive")
    try:
        rooms = REFERENCE_FIELDS if args.room == "all" else [args.room]
        cases = load_benchmark(rooms, args.limit)
        if args.sample_ids:
            by_id = {row.sample_id: row for row in cases}
            selected = list(dict.fromkeys(args.sample_ids))
            unavailable = [sample_id for sample_id in selected if sample_id not in by_id]
            if unavailable:
                raise ValueError(f"No selected repair annotation for: {', '.join(unavailable)}.")
            cases = [by_id[sample_id] for sample_id in selected]
        directory = args.run_dir or next_report_path("repair-benchmark", ".xlsx").with_suffix("")
        path = collect_predictions(cases, directory, args.workers)
        print(f"Collected predictions in {path.resolve()}.")
        errors = sum(bool(row.get("agent_error")) for row in read_predictions(path).values())
        if errors:
            print(f"Saved processing errors: {errors}.", file=sys.stderr)
            return 1
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
