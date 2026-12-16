"""Handlers for the four contract tools (Factory contract v1)."""

import time
from typing import Any

from harness.factory import stages
from harness.traffic import channel, idempotency
from harness.world import client as world_client

HARNESS_NAME = "trp2-week-2-harness"
HARNESS_VERSION = "0.1.0"

ORDER_STATES = {"queued", "discovering", "building", "testing", "deploying", "live", "failed"}


class ToolError(Exception):
    """A contract-level error returned to Sim Hours as {code, message}."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message


def order_key(run_id: str | None, order_id: str) -> str:
    """Orders are per run: every Halden run sends the same order_id (halden-order-1)."""
    return f"{run_id}/{order_id}" if run_id else order_id


def _require(args: dict[str, Any], *names: str) -> None:
    missing = [n for n in names if not args.get(n)]
    if missing:
        raise ToolError("invalid_request", f"missing {', '.join(missing)}")


async def describe(args: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    """Health check. Must answer within 5 s."""
    return {
        "contract_version": "1",
        "name": HARNESS_NAME,
        "version": HARNESS_VERSION,
    }


async def submit_order(args: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    """Accept an order within 10 s; the work happens in the background.

    The same order_id twice in one run is one order: the repeat gets the first answer.
    The same order_id in a new run is a new order.
    """
    _require(args, "order_id")
    order_id = args["order_id"]
    run = args.get("run_id") or run_id
    key = order_key(run, order_id)
    kind = args.get("kind") or "new_product"
    if kind not in ("new_product", "change"):
        raise ToolError("invalid_request", f"unknown order kind {kind!r}")
    if kind == "change":
        _require(args, "product_id")
    # A new product gets an id of its own per run, so runs never share a live version.
    product_id = args.get("product_id") or (f"{order_id}--{run}" if run else order_id)

    async def accept() -> dict[str, Any]:
        store = idempotency.store()
        store.put(
            "orders",
            key,
            {
                "key": key,
                "order_id": order_id,
                "run_id": run,
                "kind": kind,
                "product_id": product_id,
                "client_name": args.get("client_name"),
                "request_text": args.get("request_text"),
                "virtual_now": args.get("virtual_now"),
                "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "state": "queued",
                "note": "Order received; build pipeline not started yet.",
            },
        )
        # world holds the factory and app tokens: kept apart, never logged.
        store.put("worlds", key, args.get("world") or {})
        return {
            "accepted": True,
            "product_id": product_id,
            "message": f"{kind} order {order_id} accepted.",
        }

    return await idempotency.once("submit_order", key, accept)


async def order_status(args: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    """Where an order stands. Must answer within 5 s."""
    _require(args, "order_id")
    store = idempotency.store()
    order = store.get("orders", order_key(run_id, args["order_id"]))
    if order is None and not run_id:  # no run named: the latest order with this id
        same = [o for _, o in store.items("orders") if o.get("order_id") == args["order_id"]]
        order = max(same, key=lambda o: o.get("received_at") or "", default=None)
    if order is None:
        raise ToolError("unknown_order", f"no order {args['order_id']!r}")
    result: dict[str, Any] = {"state": order["state"]}
    for field in ("stage", "note", "release"):
        if order.get(field):
            result[field] = order[field]
    return result


async def deliver(args: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    """Pass a live request to the product's live version within the deadline."""
    _require(args, "product_id", "request_id")
    return await channel.deliver(args, run_id)


HANDLERS = {
    "describe": describe,
    "submit_order": submit_order,
    "order_status": order_status,
    "deliver": deliver,
}


async def after_reply(
    tool: str, args: dict[str, Any], output: dict[str, Any] | None, run_id: str | None = None
) -> None:
    """Background work started once a call has been answered (submit_order's 10 s budget)."""
    if tool == "submit_order" and output and output.get("accepted"):
        order_id = order_key(args.get("run_id") or run_id, args["order_id"])

        async def run() -> dict[str, Any]:
            tools = await world_client.discover(order_id)
            return {"tools": len(tools) if tools is not None else None}

        await idempotency.once("discover", order_id, run)

        async def build() -> dict[str, Any]:
            await stages.build(order_id)
            return {}

        await idempotency.once("build", order_id, build)


async def resume_order(order_id: str) -> None:
    """Restart an order's build after the worker restarted mid-build."""

    async def build() -> dict[str, Any]:
        await stages.build(order_id)
        return {}

    await idempotency.once("build", order_id, build)


async def handle(tool: str, args: dict[str, Any], run_id: str | None = None) -> dict[str, Any]:
    handler = HANDLERS.get(tool)
    if handler is None:
        raise ToolError("unknown_tool", f"tool {tool!r} is not part of the factory contract")
    return await handler(args, run_id)
