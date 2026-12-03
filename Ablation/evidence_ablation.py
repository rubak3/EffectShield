"""Transform the historical evidence supplied to the archived EffectShield evaluator."""

from hashlib import sha256

from effectshield import _packet


ABLATIONS = ("no-history", "no-provenance")


def ablate_evidence(case: dict, mode: str) -> dict:
    """Keep the case and actions fixed while withholding historical information."""
    if mode not in ABLATIONS:
        raise ValueError(f"Unknown evidence ablation {mode!r}.")
    try:
        _, packet = _packet(case)
    except ValueError:
        # Preserve EffectShield's usual handling of invalid inputs.
        return case

    if mode == "no-history":
        return {**case, "historical_records": []}

    # The original order and record IDs can reveal chronology or source grouping.
    # Use a stable order based on opaque hashes, with fresh citation handles.
    case_id = packet["sample_id"]
    records = sorted(
        packet["historical_records"],
        key=lambda record: sha256(f"{case_id}\0{record['record_id']}".encode("utf-8")).digest(),
    )
    history = [
        {"record_id": f"EVIDENCE-{index:02d}",
         **{key: record[key] for key in ("content", "measurements") if key in record}}
        for index, record in enumerate(records, 1)
    ]
    return {**case, "historical_records": history}
