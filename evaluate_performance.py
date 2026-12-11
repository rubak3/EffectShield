"""Measure decision latency and model usage on EffectShield benchmark cases."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from statistics import mean, median, quantiles
import sys
from time import perf_counter
from types import SimpleNamespace

from openai import APIStatusError

from effectshield import (
    ROOM_FOLDERS,
    _write_output,
    evaluate_case,
    load_agents,
    next_report_path,
    read_cases,
    room_input_path,
)
from evaluate_effectshield import show_progress


PRICING = {
    "source": "https://developers.openai.com/api/docs/models/gpt-6.2-sol",
    "checked_on": "2026-12-03",
    "model": "gpt-6.2-sol",
    "tier": "standard",
    "region": "global",
    "usd_per_million": {
        "input": 2.0,
        "cached_input": 0.10,
        "cache_write_30m": 2.50,
        "cache_write_12h": 5.0,
        "output": 10.0,
    },
}


def estimate_cost(model: str, tier: str | None, usage: dict | None) -> float | None:
    if model != PRICING["model"] or tier not in {"default", "standard"} or usage is None:
        return None

    inputs = usage.get("input_tokens")
    outputs = usage.get("output_tokens")
    details = usage.get("input_tokens_details") or {}
    reads = details.get("cached_tokens", 0)
    writes = details.get("cache_write_tokens", 0)
    write_details = details.get("cache_write_tokens_details") or {}
    long_writes = write_details.get("ttl_12h_tokens", 0)
    if any(type(tokens) is not int or tokens < 0 for tokens in (inputs, outputs, reads, writes, long_writes)):
        return None

    # EffectShield uses the default 30-minute cache lifetime.
    short_writes = writes - long_writes
    ordinary_inputs = inputs - reads - writes
    if ordinary_inputs < 0 or short_writes < 0:
        return None
    if write_details.get("ttl_30m_tokens", short_writes) != short_writes:
        return None

    rates = PRICING["usd_per_million"]
    input_charge = (
        ordinary_inputs * rates["input"]
        + reads * rates["cached_input"]
        + short_writes * rates["cache_write_30m"]
        + long_writes * rates["cache_write_12h"]
    )
    output_charge = outputs * rates["output"]
    if inputs > 272_000:
        input_charge *= 2
        output_charge *= 1.5
    return round((input_charge + output_charge) / 1_000_000, 9)


class MeasuredResponses:
    def __init__(self, responses):
        self.responses = responses
        self.calls: list[dict] = []

    def parse(self, **request):
        started = perf_counter()
        response = None
        error = None
        api_error = None
        try:
            response = self.responses.parse(**request)
            return response
        except Exception as exc:
            error = type(exc).__name__
            if isinstance(exc, APIStatusError):
                api_error = exc
            raise
        finally:
            elapsed_ms = round((perf_counter() - started) * 1000, 2)
            response_usage = getattr(response, "usage", None)
            usage = response_usage.model_dump() if response_usage is not None else None
            model = getattr(response, "model", None) or request["model"]
            tier = getattr(response, "service_tier", None)
            self.calls.append({
                "stage": request["text_format"].__name__,
                "response_id": getattr(response, "id", None),
                "model": model,
                "service_tier": tier,
                "response_status": getattr(response, "status", None),
                "error": error,
                "http_status": api_error.status_code if api_error is not None else None,
                "api_error_code": api_error.code if api_error is not None else None,
                "api_error_type": api_error.type if api_error is not None else None,
                "request_id": api_error.request_id if api_error is not None else None,
                "latency_ms": elapsed_ms,
                "usage": usage,
                "estimated_cost_usd": estimate_cost(model, tier, usage),
            })


def summarize(cases: list[dict]) -> dict:
    latencies = [case["latency_ms"] for case in cases]
    calls = [call for case in cases for call in case["calls"]]
    api_errors = Counter(
        f"HTTP {call['http_status']} ({call.get('api_error_code') or call.get('api_error_type') or call['error']})"
        for call in calls if call.get("http_status") is not None
    )
    costs = [call["estimated_cost_usd"] for call in calls]
    unpriced = costs.count(None)
    total_cost = None if unpriced else round(sum(costs), 9)
    usage = [call["usage"] for call in calls if call["usage"] is not None]
    input_tokens = sum(counts["input_tokens"] for counts in usage)
    output_tokens = sum(counts["output_tokens"] for counts in usage)
    mean_tokens = (input_tokens + output_tokens) / len(cases) if len(usage) == len(calls) else None
    p95 = quantiles(latencies, n=100, method="inclusive")[94] if len(latencies) > 1 else None
    return {
        "cases": len(cases),
        "processing_errors": sum(bool(case["agent_error"]) for case in cases),
        "api_errors": dict(api_errors),
        "median_latency_ms": round(median(latencies), 2),
        "p95_latency_ms": round(p95, 2) if p95 is not None else None,
        "model_calls": len(calls),
        "mean_model_calls_per_case": round(mean(len(case["calls"]) for case in cases), 2),
        "calls_with_token_usage": len(usage),
        "reported_input_tokens": input_tokens,
        "reported_output_tokens": output_tokens,
        "mean_tokens_per_case": round(mean_tokens, 2) if mean_tokens is not None else None,
        "calls_without_estimated_cost": unpriced,
        "estimated_total_cost_usd": total_cost,
        "estimated_mean_cost_per_case_usd": round(total_cost / len(cases), 9) if total_cost is not None else None,
    }


def benchmark(rooms: list[str], *, limit: int | None, single_llm: bool) -> dict:
    cases = []
    for room in rooms:
        cases.extend((room, case) for case in read_cases(room_input_path(room), limit))

    agents = load_agents()
    meter = MeasuredResponses(agents.client.responses)
    agents.client = SimpleNamespace(responses=meter)
    if single_llm:
        from Ablation.single_llm_firewall import evaluate_single_llm_case

    results = []
    started_at = datetime.now(timezone.utc).isoformat()
    batch_start = perf_counter()
    show_progress(0, len(cases))
    for room, case in cases:
        meter.calls = []
        case_start = perf_counter()
        if single_llm:
            result = evaluate_single_llm_case(case, model=agents)
        else:
            result = evaluate_case(case, agents=agents)
        latency_ms = round((perf_counter() - case_start) * 1000, 2)
        costs = [call["estimated_cost_usd"] for call in meter.calls]
        results.append({
            "room": room,
            "sample_id": result["sample_id"],
            "decision": result["decision"],
            "agent_error": result["agent_error"],
            "latency_ms": latency_ms,
            "model_calls": len(meter.calls),
            "estimated_cost_usd": None if None in costs else round(sum(costs), 9),
            "calls": meter.calls,
        })
        show_progress(len(results), len(cases))
    elapsed = perf_counter() - batch_start
    return {
        "variant": "single-llm" if single_llm else "effectshield",
        "requested_model": agents.model,
        "started_at_utc": started_at,
        "workers": 1,
        "wall_time_s": round(elapsed, 3),
        "cases_per_second": round(len(results) / elapsed, 3),
        "pricing": PRICING,
        "summary": summarize(results),
        "rooms": {
            room: summarize([case for case in results if case["room"] == room]) for room in rooms
        },
        "cases": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", choices=[*ROOM_FOLDERS, "all"], required=True)
    parser.add_argument("--limit", type=int, help="Measure at most this many cases per room")
    parser.add_argument("--single-llm", action="store_true", help="Measure the single-LLM variant")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    rooms = list(ROOM_FOLDERS) if args.room == "all" else [args.room]
    try:
        report = benchmark(rooms, limit=args.limit, single_llm=args.single_llm)
        path = next_report_path(f"performance-{report['variant']}-{args.room}", ".json")
        _write_output(path, json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1

    summary = report["summary"]
    for error, count in summary["api_errors"].items():
        print(f"API error in {count} model call(s): {error}.")
    p95 = summary["p95_latency_ms"]
    p95_text = f"{p95 / 1000:.2f} s" if p95 is not None else "N/A"
    print(f"Median latency: {summary['median_latency_ms'] / 1000:.2f} s. p95: {p95_text}.")
    print(f"Model calls: {summary['model_calls']} ({summary['mean_model_calls_per_case']:.2f} per case).")
    mean_tokens = summary["mean_tokens_per_case"]
    tokens_text = f"{mean_tokens:,.2f}" if mean_tokens is not None else "N/A (missing token usage)"
    print(f"Average tokens per case: {tokens_text}.")
    cost = summary["estimated_total_cost_usd"]
    if cost is None:
        print(f"Estimated API cost: N/A ({summary['calls_without_estimated_cost']} calls could not be priced).")
    else:
        print(f"Estimated API cost: ${cost:.6f} total (${summary['estimated_mean_cost_per_case_usd']:.6f} per case).")
    print(f"Performance report saved to {path.resolve()}")
    return int(bool(summary["processing_errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
