"""Records every stage run to ledger/<product>.jsonl.

One line per stage run: product, stage, harness, model, tokens, cost, time,
outcome and commit. RESULTS.md is computed from these lines, never typed.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

LEDGER_DIR = Path(os.getenv("HARNESS_LEDGER_DIR", "ledger"))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80] or "unknown"


def record(product_id: str, stage: str, *, harness: str, model: str | None, outcome: str,
           seconds: float, tokens_in: int = 0, tokens_out: int = 0, cost_usd: float = 0.0,
           commit: str | None = None, run_id: str | None = None, order_id: str | None = None,
           version: str | None = None, note: str = "") -> dict[str, Any]:
    row = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "product_id": product_id, "version": version, "stage": stage,
        "harness": harness, "model": model,
        "tokens_in": int(tokens_in), "tokens_out": int(tokens_out),
        "cost_usd": round(float(cost_usd), 6), "seconds": round(float(seconds), 2),
        "outcome": outcome, "commit": commit, "run_id": run_id, "order_id": order_id,
        "note": note[:300],
    }
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    with open(LEDGER_DIR / f"{_safe(product_id)}.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def rows(product_id: str | None = None) -> list[dict[str, Any]]:
    paths = [LEDGER_DIR / f"{_safe(product_id)}.jsonl"] if product_id else sorted(LEDGER_DIR.glob("*.jsonl"))
    out: list[dict[str, Any]] = []
    for p in paths:
        if p.exists():
            out += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    return out


def total_cost() -> float:
    """Model spend recorded across every product (the spend guard's input)."""
    return round(sum(r.get("cost_usd") or 0.0 for r in rows()), 6)
