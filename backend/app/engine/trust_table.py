"""The trust table from the Trust Lab (M1), as the engine reads it (docs/interface.md §8).

File: trust-lab/output/trust_table.json, path from TRUST_TABLE_PATH. Shape:
    {"version": "...", "factors": {"face": {"laptop_normal": {"trust": 0.9, "ci": [..], "n": 120}, ...}}}

Rules for gaps (interface §8):
    condition missing  -> the factor's average over the conditions it has
    factor missing     -> 0.5 ("unknown")
A missing or broken file is not fatal: the engine then uses 0.5 for everything and logs a warning,
so logins keep working while the Trust Lab fixes the file.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

UNKNOWN_TRUST = 0.5
# backend/app/engine/trust_table.py -> repository root -> trust-lab/output/trust_table.json
DEFAULT_PATH = Path(__file__).resolve().parents[3] / "trust-lab" / "output" / "trust_table.json"


@dataclass(frozen=True)
class TrustTable:
    version: str = "none"
    values: dict[str, dict[str, float]] = field(default_factory=dict)  # factor -> condition -> trust

    def trust(self, factor: str, condition: str) -> float:
        """Trust of one factor in one condition, 0..1, with the interface §8 rules for gaps."""
        by_condition = self.values.get(factor)
        if not by_condition:
            return UNKNOWN_TRUST
        if condition in by_condition:
            return by_condition[condition]
        return sum(by_condition.values()) / len(by_condition)

    @classmethod
    def from_dict(cls, data: dict) -> "TrustTable":
        values: dict[str, dict[str, float]] = {}
        for factor, conditions in (data.get("factors") or {}).items():
            for condition, cell in (conditions or {}).items():
                value = float(cell["trust"])
                if not 0.0 <= value <= 1.0:
                    raise ValueError(f"trust of {factor}/{condition} must be in 0..1, got {value}")
                values.setdefault(factor, {})[condition] = value
        return cls(version=str(data.get("version", "unknown")), values=values)


def load_trust_table(path: str | Path | None = None) -> TrustTable:
    """Read the table; on any problem return an empty table (everything 0.5) and log why."""
    path = Path(path or os.getenv("TRUST_TABLE_PATH") or DEFAULT_PATH)
    try:
        table = TrustTable.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        logger.warning("trust table not found at %s: every factor gets trust %.1f", path, UNKNOWN_TRUST)
        return TrustTable()
    except (ValueError, KeyError, TypeError) as error:
        logger.error("trust table %s is broken (%s): every factor gets trust %.1f", path, error, UNKNOWN_TRUST)
        return TrustTable()
    logger.info("trust table %s loaded (version %s)", path, table.version)
    return table
