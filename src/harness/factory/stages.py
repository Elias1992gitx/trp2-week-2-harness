"""Runs each stage for a product: build a version, put it live, tell the world.

New product: register 1.0.0, set it live, call mark_build_complete (no webhook_url:
over the relay, webhooks come through the inbox). Change order: register the next
minor version, switch traffic to it, call report_change_live.
The live version of each product is kept in the store, so a restart keeps serving it.
"""

import time
from typing import Any

import anyio

from harness.deploy import registry
from harness.traffic import idempotency
from harness.world import client as world_client

FIRST_VERSION = "1.0.0"


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


async def stub_app(args: dict[str, Any]) -> dict[str, Any]:
    """Stub release for the contract check: accepts every delivery, acts on nothing."""
    return {"status": "handled", "summary": f"Stub release received {args.get('kind') or 'a request'}."}


def app_for(version: str) -> registry.App:
    return stub_app


def _next_version(version: str) -> str:
    major, minor, *_ = (version.split(".") + ["0", "0"])[:3]
    return f"{major}.{int(minor) + 1}.0"


def _update_order(order_id: str, **fields: Any) -> None:
    store = idempotency.store()
    order = store.get("orders", order_id) or {}
    order.update(fields)
    store.put("orders", order_id, order)


def restore(product_id: str) -> None:
    """Re-register a product's live version after a restart (no-op if already live)."""
    if registry.live(product_id) is not None:
        return
    product = idempotency.store().get("products", product_id)
    if product:
        registry.register(product_id, product["version"], app_for(product["version"]))
        registry.set_live(product_id, product["version"])


def _go_live(product_id: str, version: str) -> None:
    registry.register(product_id, version, app_for(version))
    registry.set_live(product_id, version)
    idempotency.store().put("products", product_id, {"product_id": product_id, "version": version})


async def _world_call(order_id: str, tool: str, args: dict[str, Any]) -> Any:
    world = idempotency.store().get("worlds", order_id) or {}
    url, token = world.get("mcp_url") or "", world.get("factory_token") or ""
    if not url.startswith("http") or not token:
        return None  # contract check placeholder world: nothing to tell
    last: Exception | None = None
    for attempt in range(3):  # world tools are repeat-safe
        try:
            async with world_client.connect(url, token) as session:
                result = await session.call_tool(tool, args)
            data = result.structured_content
            if result.is_error or (isinstance(data, dict) and data.get("ok") is False):
                text = " ".join(c.text for c in result.content if getattr(c, "text", None))
                err = (data or {}).get("error") if isinstance(data, dict) else None
                raise RuntimeError(f"{tool} refused: {str(err or text)[:200]}")
            return data
        except Exception as e:
            last = e
            await anyio.sleep(1 + attempt)
    raise last  # type: ignore[misc]


async def build(order_id: str) -> None:
    """Take an accepted order to live. Never raises: failures show in order_status."""
    order = idempotency.store().get("orders", order_id) or {}
    product_id = order.get("product_id") or order_id
    try:
        _update_order(order_id, state="building", stage="build", note="Building the release.")
        if order.get("kind") == "change":
            restore(product_id)
            current = (idempotency.store().get("products", product_id) or {}).get("version")
            version = _next_version(current or FIRST_VERSION)
            _update_order(order_id, state="deploying", stage="deploy")
            _go_live(product_id, version)
            await _world_call(order_id, "report_change_live", {"order_id": order_id, "version": version})
        else:
            version = FIRST_VERSION
            _update_order(order_id, state="deploying", stage="deploy")
            _go_live(product_id, version)
            release = {
                "product_id": product_id,
                "version": version,
                "notes": "Stub release served through the Sim Hours relay.",
            }
            await _world_call(order_id, "mark_build_complete", {"order_id": order_id, "release": release})
        _update_order(
            order_id,
            state="live",
            stage="live",
            note=f"Version {version} is live.",
            release={"version": version, "product_id": product_id},
        )
        _log(f"order {order_id}: {product_id} {version} live")
    except Exception as e:
        _update_order(order_id, state="failed", stage="deploy", note=f"Build failed: {type(e).__name__}.")
        _log(f"order {order_id}: build failed ({type(e).__name__}: {str(e)[:200]})")
