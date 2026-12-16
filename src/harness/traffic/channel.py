"""Routes each delivery to the live version within the deadline; logs to deliveries/."""

import json
import os
import time
from typing import Any

from harness.deploy import registry
from harness.traffic import idempotency

DELIVERIES_DIR = "deliveries"
SUMMARY_MAX = 2000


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
    return await idempotency.once("deliver", f"{run_id}/{request_id}" if run_id else request_id, serve)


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
