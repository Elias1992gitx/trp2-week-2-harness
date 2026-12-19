"""Routes each stage to a coding harness and a model.

The harness is "openrouter-chat": one chat completion per stage through
OpenRouter's OpenAI-compatible API. Each route carries its reason. A route can
be changed with HARNESS_ROUTE_<STAGE>=<model>; every change is written to
ledger/routing.jsonl with its reason, so RESULTS.md can show its effect.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

HARNESS = "openrouter-chat"


@dataclass(frozen=True)
class Route:
    stage: str
    model: str
    reason: str
    max_tokens: int
    reasoning_tokens: int | None = None  # cap on hidden reasoning (OpenRouter "reasoning.max_tokens")


ROUTES: dict[str, Route] = {
    # Short, structured work: a cheap fast model is enough.
    "analyse": Route("analyse", "deepseek/deepseek-v4.1-flash",
                     "plans discovery questions from the brief: short structured output, cheapest capable model", 20000),
    # Every route change below is in ledger/routing.jsonl with its reason and measured effect.
    "mold": Route("mold", "anthropic/claude-haiku-5.5",
                  "turns the answers into rules with sources and marked defaults; no hidden reasoning tokens, so fast", 16000),
    "implement": Route("implement", "anthropic/claude-haiku-5.5",
                       "writes the app: fast enough for a change order mid-shift ($0.10/$0.50 per M tokens)",
                       64000, reasoning_tokens=0),
    "repair": Route("repair", "anthropic/claude-haiku-5.5",
                    "fixes the code from the gate's verdict: same model as the builder", 64000, reasoning_tokens=0),
    "read": Route("read", "deepseek/deepseek-v4.1-flash",
                  "classifies one customer message into the app's options at run time: cheapest model, temperature 0", 400),
    # The examiner must be a different vendor from the builder: a second opinion, not a copy.
    "examine": Route("examine", "openai/gpt-5.6-luna",
                     "writes the holdout checks: a different vendor (OpenAI) from the builder (Anthropic)", 32000),
}

ROUTING_LOG = Path("ledger/routing.jsonl")


def route(stage: str) -> Route:
    base = ROUTES[stage]
    override = os.getenv(f"HARNESS_ROUTE_{stage.upper()}")
    if override and override != base.model:
        reason = os.getenv(f"HARNESS_ROUTE_{stage.upper()}_REASON", "operator override")
        _log_change(stage, base.model, override, reason)
        return Route(stage, override, reason, base.max_tokens)
    return base


_logged: set[tuple[str, str]] = set()


def _log_change(stage: str, old: str, new: str, reason: str) -> None:
    if (stage, new) in _logged:
        return
    _logged.add((stage, new))
    ROUTING_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(ROUTING_LOG, "a") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "stage": stage, "from": old, "to": new, "reason": reason}) + "\n")


def record_change(stage: str, old: str, new: str, reason: str, evidence: str) -> None:
    """A routing change made in the code (not by override): logged with its reason and evidence."""
    ROUTING_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(ROUTING_LOG, "a") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "stage": stage,
                            "from": old, "to": new, "reason": reason, "evidence": evidence}) + "\n")
