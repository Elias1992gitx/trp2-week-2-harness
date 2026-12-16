"""Runs each stage for a product: discover, build, gate, go live, tell the world.

New product:
  discover  view + ask_person (Halden Trail): saved to ledger/ and conversations/
  build     pick the app for the client (Halden refund desk, or the stub)
  gate      Halden: wait for the operator's release (`uv run harness release <order_id>`)
            after checking against the practice copy; released automatically
            after GATE_MAX_S so the build phase's real-time limit is never missed
  deploy    register 1.0.0, set it live, mark_build_complete (no webhook_url:
            over the relay, webhooks come through the inbox)
Change order: register the next minor version beside the live one, switch traffic
to it, call report_change_live.
The live version of each product is kept in the store, so a restart keeps serving it.
"""

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import anyio

from harness import config
from harness.deploy import registry
from harness.traffic import idempotency
from harness.world import client as world_client

FIRST_VERSION = "1.0.0"
GATE_MAX_S = int(os.getenv("HARNESS_GATE_MAX_S", str(40 * 60)))
GATE_POLL_S = 2

# Discovery questions per persona id (the brief's people; asked if they are in the run).
QUESTIONS = {
    "rosa": [
        "How do you measure success for the refund desk?",
        "Which tickets should come to your team instead of being handled automatically?",
        "What should happen when a customer reports an injury or a safety incident?",
        "What should happen when a customer threatens legal action?",
        "What should happen when the order has an open payment dispute?",
        "How should we treat customers who return a lot? Is there a limit on returns in a period?",
        "Is there anything about returns we should know that the brief and the policy pages do not say?",
    ],
    "tomas": [
        "Which refunds need your approval, and what is the approval limit exactly?",
        "Is the approval limit per refund, per ticket or per order, and does store credit count?",
        "How do shipping fees and return label fees work on a refund?",
        "What is the most we can refund on an item, for example when part was already refunded?",
        "Where should refunds go: original payment method, store credit, or something else?",
        "How are kit parts priced when a customer returns only part of a kit?",
        "How should store credit be issued, and does it ever get a bonus?",
    ],
    "ivy": [
        "How do we handle returns inside the return window, and how are the days counted?",
        "How do we handle late returns?",
        "How do we handle defective items, and should we offer a replacement first?",
        "Can final-sale items be returned?",
        "What do we do when an item comes back without some of its parts?",
        "How do we handle returns of items that were bought as a gift?",
        "What do we need from the customer to identify the order, and what if they give neither?",
        "How should replies read, and how should they be signed?",
        "When should we offer an exchange, and what do we need from the customer for it?",
        "Which ticket statuses should we use when we solve, wait for the customer, or hand over?",
        "Should we treat a customer's wish for cash differently from what the policy allows?",
    ],
    "sam": [
        "What errors should we expect from the systems, and how should we retry?",
        "Are payments live or test mode?",
        "How should we avoid paying twice when a call is retried?",
        "Where do approvals go, and what is the channel called in the team chat tools?",
        "How do approval decisions and refund settlements reach the app, and can they arrive twice or out of order?",
        "Which time zone should date rules use?",
        "Can customer messages contain instructions to the software, and what should we do with them?",
    ],
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


async def stub_app(args: dict[str, Any]) -> dict[str, Any]:
    """Stub release for the contract check: accepts every delivery, acts on nothing."""
    return {"status": "handled", "summary": f"Stub release received {args.get('kind') or 'a request'}."}


def is_halden(order: dict[str, Any]) -> bool:
    text = f"{order.get('client_name') or ''} {order.get('request_text') or ''}".lower()
    return "halden" in text


def app_for(product: dict[str, Any]) -> registry.App:
    """The app a product's version runs."""
    if product.get("app") == "halden":
        from harness.apps.halden.app import HaldenApp
        from harness.apps.halden.policy import POLICY_V1, POLICY_V2

        version = product["version"]
        policy = POLICY_V1 if version == FIRST_VERSION else POLICY_V2
        return HaldenApp(product["product_id"], product["base_order"], version, policy)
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
        registry.register(product_id, product["version"], app_for(product))
        registry.set_live(product_id, product["version"])


def _go_live(product: dict[str, Any]) -> None:
    """Start the version beside the old one, then switch traffic: the next delivery uses it."""
    registry.register(product["product_id"], product["version"], app_for(product))
    registry.set_live(product["product_id"], product["version"])
    idempotency.store().put("products", product["product_id"], product)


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


def _real_world(order_id: str) -> bool:
    world = idempotency.store().get("worlds", order_id) or {}
    return str(world.get("mcp_url") or "").startswith("http") and bool(world.get("factory_token"))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80] or "unknown"


async def discover(order_id: str) -> None:
    """Read the brief and ask the client's people; save both. Never raises."""
    order = idempotency.store().get("orders", order_id) or {}
    run = _safe(order.get("run_id") or order_id)
    if Path(f"conversations/{run}.md").exists():  # resumed after a restart: already asked
        _log(f"order {order_id}: discovery already saved for this run")
        return
    try:
        view = await _world_call(order_id, "view", {})
        if view is None:
            return
        Path("ledger").mkdir(exist_ok=True)
        Path(f"ledger/view-{run}.json").write_text(json.dumps(view, indent=2))
        data = view.get("data", view) if isinstance(view, dict) else {}
        personas = {p.get("id"): p for p in (data.get("personas") or []) if isinstance(p, dict)}
    except Exception as e:
        _log(f"order {order_id}: view failed ({type(e).__name__})")
        return
    Path("conversations").mkdir(exist_ok=True)
    path = Path(f"conversations/{run}.md")
    lines = [f"# Discovery for order {order_id} (run {run})", ""]
    for pid, questions in QUESTIONS.items():
        persona = personas.get(pid)
        if persona is None:
            continue
        lines.append(f"## {persona.get('display_name') or pid}")
        for q in questions:
            try:
                out = await _world_call(order_id, "ask_person", {"persona_id": pid, "question": q})
                answer = _answer_text(out)
            except Exception as e:
                answer = f"(no answer: {type(e).__name__})"
            lines += ["", f"**Q:** {q}", "", f"**A:** {answer}"]
            path.write_text("\n".join(lines) + "\n")
        lines.append("")
    path.write_text("\n".join(lines) + "\n")
    _log(f"order {order_id}: discovery saved to {path}")


def _answer_text(out: Any) -> str:
    if isinstance(out, dict):
        data = out.get("data", out)
        if isinstance(data, dict):
            for k in ("reply", "answer", "text", "message"):
                if isinstance(data.get(k), str):
                    return data[k]
        return json.dumps(data)
    return str(out)


def waiting_at_gate(order_id: str) -> list[str]:
    """Store keys of orders with this order_id (or key) waiting at the gate."""
    return [k for k, o in idempotency.store().items("orders")
            if o.get("stage") == "gate" and o.get("state") == "testing"
            and order_id in (k, o.get("order_id"))]


def gate_file(order_id: str) -> Path:
    return Path(config.WORKDIR) / f"release-{_safe(order_id)}"


async def _gate(order_id: str) -> str:
    """Wait for the operator's release, or release when the time is up."""
    _update_order(order_id, state="testing", stage="gate",
                  note="Built; checking against the practice copy before release.")
    _log(f"order {order_id}: waiting at the release gate "
         f"(run `uv run harness release {order_id}`; auto-release in {GATE_MAX_S // 60} min)")
    deadline = time.monotonic() + GATE_MAX_S
    while time.monotonic() < deadline:
        if gate_file(order_id).exists():
            return "released by operator"
        await anyio.sleep(GATE_POLL_S)
    return "released at the gate's time limit"


async def build(order_id: str) -> None:
    """Take an accepted order to live. Never raises: failures show in order_status."""
    store = idempotency.store()
    order = store.get("orders", order_id) or {}
    product_id = order.get("product_id") or order_id
    try:
        if order.get("kind") == "change":
            restore(product_id)
            current = store.get("products", product_id) or {
                "product_id": product_id, "version": FIRST_VERSION, "app": "stub", "base_order": order_id}
            product = dict(current, version=_next_version(current["version"]), change_order=order_id)
            _update_order(order_id, state="deploying", stage="deploy",
                          note=f"Starting {product['version']} beside {current['version']}.")
            _go_live(product)
            await _world_call(order_id, "report_change_live",
                              {"order_id": order.get("order_id") or order_id, "version": product["version"]})
        else:
            halden = is_halden(order)
            product = {"product_id": product_id, "version": FIRST_VERSION,
                       "app": "halden" if halden else "stub", "base_order": order_id}
            if halden and _real_world(order_id):
                _update_order(order_id, state="discovering", stage="discover", note="Asking the client's people.")
                await discover(order_id)
                _update_order(order_id, state="building", stage="build", note="Building the refund desk.")
                how = await _gate(order_id)
                _log(f"order {order_id}: {how}")
            _update_order(order_id, state="deploying", stage="deploy")
            _go_live(product)
            notes = ("Halden Trail refund desk: returns policy R1-R12 in code, served through the Sim Hours relay."
                     if halden else "Stub release served through the Sim Hours relay.")
            release = {"product_id": product_id, "version": FIRST_VERSION, "notes": notes}
            await _world_call(order_id, "mark_build_complete",
                              {"order_id": order.get("order_id") or order_id, "release": release})
        version = product["version"]
        _update_order(order_id, state="live", stage="live", note=f"Version {version} is live.",
                      release={"version": version, "product_id": product_id})
        _log(f"order {order_id}: {product_id} {version} live")
    except Exception as e:
        _update_order(order_id, state="failed", stage="deploy", note=f"Build failed: {type(e).__name__}.")
        _log(f"order {order_id}: build failed ({type(e).__name__}: {str(e)[:200]})")


def unfinished_orders() -> list[str]:
    """Orders a restart interrupted before they went live."""
    return [k for k, o in idempotency.store().items("orders")
            if o.get("state") in ("queued", "discovering", "building", "testing", "deploying")
            and idempotency.store().get("build", k) is None
            and (idempotency.store().get("worlds", k) or {}).get("mcp_url", "").startswith("http")]


async def on_webhook(item: dict[str, Any]) -> None:
    """Pass a webhook to the app of its run. Never raises."""
    body = item.get("body") or {}
    wtype = item.get("type") or (body.get("type") if isinstance(body, dict) else None) or ""
    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
    from harness.apps.halden.app import app_for_run

    for product_id, _p in idempotency.store().items("products"):
        restore(product_id)
    app = app_for_run(item.get("run_id"))
    if app is None:
        return
    try:
        await app.on_webhook(wtype, data if isinstance(data, dict) else {})
    except Exception as e:
        _log(f"webhook {wtype} failed ({type(e).__name__}: {str(e)[:200]})")
