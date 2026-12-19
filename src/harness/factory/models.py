"""One chat completion through OpenRouter, recorded in the ledger.

The key is read from OPENROUTER_API_KEY and never logged. Each call asks
OpenRouter for its usage accounting, so the ledger's cost is OpenRouter's own
figure, not an estimate.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

import anyio

from harness.factory import ledger, router
from harness.guiderails import budget

BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
TIMEOUT_S = 240


class ModelError(RuntimeError):
    pass


@dataclass
class Completion:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    seconds: float


def _post(payload: dict[str, Any]) -> dict[str, Any]:
    key = os.getenv("OPENROUTER_API_KEY", "")
    if not key:
        raise ModelError("OPENROUTER_API_KEY is not set")
    if "PYTEST_CURRENT_TEST" in os.environ:
        raise ModelError("tests never call a paid model")
    req = urllib.request.Request(
        BASE_URL + "/chat/completions", data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "X-Title": "trp2-week-2-harness"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise ModelError(f"HTTP {e.code}: {body}") from None


async def complete(stage: str, system: str, user: str, *, product_id: str, run_id: str | None = None,
                   order_id: str | None = None, version: str | None = None,
                   json_mode: bool = False) -> Completion:
    """Run one stage's completion and record it. Raises ModelError or BudgetExceeded."""
    r = router.route(stage)
    budget.check()
    payload: dict[str, Any] = {
        "model": r.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": r.max_tokens, "temperature": 0,
        "usage": {"include": True},
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if getattr(r, "reasoning_tokens", None) == 0:  # no hidden reasoning: the whole budget goes to the answer
        payload["reasoning"] = {"enabled": False}
    elif getattr(r, "reasoning_tokens", None):
        payload["reasoning"] = {"max_tokens": r.reasoning_tokens}
    started = time.monotonic()
    outcome, note = "ok", ""
    data: dict[str, Any] = {}
    try:
        last: Exception | None = None
        for attempt in range(3):
            try:
                data = await anyio.to_thread.run_sync(_post, payload)
                if data.get("error"):
                    raise ModelError(str(data["error"])[:300])
                break
            except ModelError as e:
                last = e
                if "HTTP 4" in str(e) and "HTTP 429" not in str(e):
                    raise
                await anyio.sleep(3 * (attempt + 1))
        else:
            raise last  # type: ignore[misc]
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        reasoning = ((data.get("usage") or {}).get("completion_tokens_details") or {}).get("reasoning_tokens")
        if not text.strip():
            raise ModelError(f"empty completion (finish_reason={choice.get('finish_reason')}, "
                             f"reasoning_tokens={reasoning})")
        if choice.get("finish_reason") == "length":
            note = "stopped at max_tokens"
        if reasoning:
            note = (note + f"; reasoning_tokens={reasoning}").lstrip("; ")
        return Completion(text, data.get("model") or r.model, *_usage(data), time.monotonic() - started)
    except Exception as e:
        outcome, note = "error", f"{type(e).__name__}: {str(e)[:200]}"
        raise
    finally:
        tin, tout, cost = _usage(data)
        ledger.record(product_id, stage, harness=router.HARNESS, model=data.get("model") or r.model,
                      outcome=outcome, seconds=time.monotonic() - started, tokens_in=tin, tokens_out=tout,
                      cost_usd=cost, run_id=run_id, order_id=order_id, version=version, note=note)


def _usage(data: dict[str, Any]) -> tuple[int, int, float]:
    u = data.get("usage") or {}
    return int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0), float(u.get("cost") or 0.0)


def _get(path: str) -> dict[str, Any]:
    key = os.getenv("OPENROUTER_API_KEY", "")
    req = urllib.request.Request(BASE_URL + path, headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def check() -> int:
    """Free check: the key's limit and usage, and whether each routed model exists. Spends nothing."""
    print(f"OpenRouter: {BASE_URL}  (key set: {'yes' if os.getenv('OPENROUTER_API_KEY') else 'NO'})")
    try:
        k = _get("/key").get("data") or {}
    except urllib.error.HTTPError as e:
        print(f"key check failed: HTTP {e.code}")
        return 1
    print(f"key: limit ${k.get('limit')}  used ${k.get('usage')}  remaining ${k.get('limit_remaining')}"
          f"  free tier: {k.get('is_free_tier')}")
    print(f"harness budget guard: ${budget.BUDGET_USD:.2f}; spent so far per ledger: ${ledger.total_cost():.4f}")
    models = {m["id"]: m for m in _get("/models").get("data", [])}
    ok = True
    for stage, r in router.ROUTES.items():
        m = models.get(r.model)
        if not m:
            ok = False
            print(f"  {stage:9} {r.model:38} MISSING on OpenRouter")
            continue
        p = m.get("pricing") or {}
        print(f"  {stage:9} {r.model:38} ${float(p.get('prompt', 0))*1e6:.2f} in / "
              f"${float(p.get('completion', 0))*1e6:.2f} out per M tokens")
    return 0 if ok else 2


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv
    load_dotenv()
    sys.exit(check())
