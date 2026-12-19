"""Routes each delivery to the live version within the deadline; logs to deliveries/."""

import json
import os
import time
from typing import Any

import anyio

from harness.deploy import registry
from harness.traffic import idempotency

DELIVERIES_DIR = "deliveries"
SUMMARY_MAX = 2000
# Sim Hours waits 60 s for a deliver answer (endpoint_timeout at latency_ms 60518, run 2).
# Answer by this many seconds; slower work goes on in the background.
ANSWER_BY_S = 45.0
# Set by the relay: the task group that outlives a single call.
BACKGROUND: Any = None


async def deliver(args: dict[str, Any], run_id: str | None = None) -> dict[str, Any]:
    """Pass one delivery to the product's live version, at most once per request_id."""
    request_id = args["request_id"]

    async def serve() -> dict[str, Any]:
        from harness.factory import stages  # late import: stages imports the world client

        stages.restore(args.get("product_id", ""))
        live = registry.live(args.get("product_id", ""))
        if live is None:
            result = {
                "request_id": request_id,
                "status": "rejected",
                "summary": "No live version of this product.",
            }
        else:
            version, app = live
            answer = await app(args)
            result = {
                "request_id": request_id,
                "status": answer["status"],
                "served_by_version": version,
            }
            if answer.get("summary"):
                result["summary"] = str(answer["summary"])[:SUMMARY_MAX]
        _log_delivery(run_id, args, result)
        return result

    # request ids are per run: a new run may reuse one
    key = f"{run_id}/{request_id}" if run_id else request_id
    if BACKGROUND is None:  # tests and one-off calls: no deadline to protect
        return await idempotency.once("deliver", key, serve)

    done = anyio.Event()
    box: dict[str, Any] = {}

    async def work() -> None:
        try:
            box["result"] = await idempotency.once("deliver", key, serve)
        except Exception as e:  # the background task must not take the worker down
            box["error"] = e
        finally:
            done.set()

    BACKGROUND.start_soon(work)
    with anyio.move_on_after(ANSWER_BY_S):
        await done.wait()
    if "result" in box:
        return box["result"]
    if "error" in box:
        raise box["error"]
    live = registry.live(args.get("product_id", ""))
    print(f"{time.strftime('%H:%M:%S')} {request_id}: still working after {ANSWER_BY_S:.0f}s; "
          "answered deferred, finishing in the background", flush=True)
    return {"request_id": request_id, "status": "deferred",
            "summary": "Received and in progress; the decision is being completed and recorded.",
            **({"served_by_version": live[0]} if live else {})}


def _log_delivery(run_id: str | None, args: dict[str, Any], result: dict[str, Any]) -> None:
    """One line per served delivery. No payload: it holds customer text."""
    os.makedirs(DELIVERIES_DIR, exist_ok=True)
    record = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "run_id": run_id,
        "product_id": args.get("product_id"),
        "request_id": result["request_id"],
        "kind": args.get("kind"),
        "virtual_now": args.get("virtual_now"),
        "status": result["status"],
        "served_by_version": result.get("served_by_version"),
    }
    path = os.path.join(DELIVERIES_DIR, f"{run_id or 'no-run'}.jsonl")
    with open(path, "a") as f:
        f.write(json.dumps(record) + "\n")
