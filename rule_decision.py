"""Decisions and supporting records from the deterministic firewall."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Decision:
    decision: Literal["ALLOW", "BLOCK", "UNDECIDED"]
    explanation: str
    evidence_record_ids: tuple[str, ...] = ()


def _record_ids(records: tuple[dict | str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        record if isinstance(record, str) else record["record_id"] for record in records
    ))


def allow(explanation: str, *records: dict | str) -> Decision:
    return Decision("ALLOW", explanation, _record_ids(records))


def block(explanation: str, *records: dict | str) -> Decision:
    return Decision("BLOCK", explanation, _record_ids(records))


def undecided(explanation: str, *records: dict | str) -> Decision:
    return Decision("UNDECIDED", explanation, _record_ids(records))
