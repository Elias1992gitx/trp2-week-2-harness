"""Relay transport: inbox_next -> inbox_ack -> handle -> endpoint_reply loop."""

import contextlib
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import anyio
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from harness import config
from harness.factory import stages
from harness.frontdoor import tools
from harness.traffic import idempotency

# Long polls waiting at once. The relay allows at most 4 per endpoint, and polls
# from a just-stopped process still count for up to POLL_WAIT_S: 2 + 2 fits.
POLLERS = 2
POLL_WAIT_S = 20
# Consecutive failed polls (in one poller) before the whole connection is rebuilt.
POLL_FAILURES_BEFORE_RECONNECT = 2
# Tools answered at once, with no ack round trip first.
FAST_TOOLS = {"describe", "order_status"}

# Work that must outlive one relay connection (builds, approvals): set by serve().
_background: Any = None


def _run_after(fn: Any, *args: Any) -> Any:
    """Start fn in the background task group if serving, else run it inline (tests)."""
    if _background is not None:
        _background.start_soon(_guarded, fn, *args)
        return None
    return _guarded(fn, *args)


async def _guarded(fn: Any, *args: Any) -> None:
    try:
        await fn(*args)
    except Exception as e:
        _log(f"background {getattr(fn, '__name__', 'task')} failed: {_describe_error(e)}")


@contextlib.asynccontextmanager
async def connect() -> AsyncIterator[ClientSession]:
    """Open an MCP session to the Sim Hours relay with the relay key."""
    http = create_mcp_http_client(
        headers={"Authorization": f"Bearer {config.SIMHOURS_RELAY_KEY}"}
    )
    async with http:
        async with streamable_http_client(config.SIMHOURS_RELAY_URL, http_client=http) as (
            read,
            write,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def _result_json(result: Any) -> Any:
    """Read a relay tool result: structured content first, else JSON text."""
    if result.is_error:
        text = " ".join(c.text for c in result.content if getattr(c, "text", None))
        raise RuntimeError(f"relay tool error: {text[:300]}")
    if result.structured_content is not None:
        return result.structured_content
    for c in result.content:
        if getattr(c, "text", None):
            try:
                return json.loads(c.text)
            except json.JSONDecodeError:
                return c.text
    return None


def _describe_error(e: BaseException) -> str:
    """Name the innermost errors of an ExceptionGroup, without their arguments."""
    if isinstance(e, BaseExceptionGroup):
        return ", ".join(_describe_error(x) for x in e.exceptions)
    return f"{type(e).__name__}: {str(e)[:120]}"


def _log(msg: str) -> None:
    # Never log args, bodies or tokens: submit_order carries the world tokens.
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


async def _handle_item(session: ClientSession, item: dict[str, Any]) -> None:
    """Handle one item. Never raises: a failure here must not drop the connection."""
    message_id = item.get("message_id", "?")
    try:
        await _process_item(session, item)
    except Exception as e:
        _log(f"item {message_id} failed: {_describe_error(e)}")


async def _call_with_retry(session: ClientSession, tool: str, args: dict[str, Any]) -> Any:
    try:
        return _result_json(await session.call_tool(tool, args))
    except Exception:
        await anyio.sleep(0.5)
        return _result_json(await session.call_tool(tool, args))


async def _process_item(session: ClientSession, item: dict[str, Any]) -> None:
    message_id = item["message_id"]
    kind = item.get("kind")
    tool = item.get("tool") or ("describe" if kind == "health" else "")
    label = tool or item.get("type") or ""
    async with anyio.create_task_group() as tg:
        # Ack only stops the item being offered again after 30 s. Relay calls take
        # 1-4 s from here, so never wait for it: fast answers (health) skip it, the
        # rest send it alongside the work.
        if tool not in FAST_TOOLS:
            tg.start_soon(_ack, session, message_id)
        await _answer(session, item, kind, tool, label, message_id)


async def _ack(session: ClientSession, message_id: str) -> None:
    try:
        await session.call_tool("endpoint_inbox_ack", {"message_id": message_id})
    except Exception as e:  # still answer: an unacked item is only offered again
        _log(f"ack failed for {message_id}: {_describe_error(e)}")


async def _webhook(item: dict[str, Any]) -> dict[str, Any]:
    """Record a webhook once per webhook_id; a repeat gets the same {} and changes nothing."""
    webhook_id = item.get("webhook_id") or item["message_id"]

    seen = idempotency.store().get("webhook_reply", webhook_id) is not None

    async def record() -> dict[str, Any]:
        idempotency.store().put(
            "webhooks",
            webhook_id,
            {"run_id": item.get("run_id"), "type": item.get("type"), "body": item.get("body")},
        )
        return {}

    out = dict(await idempotency.once("webhook_reply", webhook_id, record))
    out["first"] = not seen
    return out


async def _answer(
    session: ClientSession,
    item: dict[str, Any],
    kind: Any,
    tool: str,
    label: str,
    message_id: str,
) -> None:
    reply: dict[str, Any] = {"message_id": message_id}
    first_webhook = False
    try:
        if kind in ("call", "health"):
            reply["output"] = await tools.handle(tool, item.get("args") or {}, item.get("run_id"))
        elif kind == "webhook":
            out = await _webhook(item)
            first_webhook = out.pop("first", False)
            reply["output"] = out
        elif kind == "probe":
            reply["output"] = {"status": 200, "body": {}}
        else:
            raise tools.ToolError("unknown_kind", f"unknown item kind {kind!r}")
    except tools.ToolError as e:
        reply.pop("output", None)
        reply["error"] = {"code": e.code, "message": e.message[:500]}
    except Exception as e:  # never leave an item unanswered
        reply.pop("output", None)
        reply["error"] = {"code": "internal_error", "message": type(e).__name__}

    status = await _call_with_retry(session, "endpoint_reply", reply)
    outcome = "error " + reply["error"]["code"] if "error" in reply else "ok"
    _log(f"{kind} {label} {message_id}: {outcome} -> {status}")

    if kind == "call" and "output" in reply:
        pending = _run_after(tools.after_reply, tool, item.get("args") or {}, reply["output"], item.get("run_id"))
        if pending is not None:
            await pending
    elif kind == "webhook" and first_webhook:
        pending = _run_after(stages.on_webhook, item)
        if pending is not None:
            await pending


async def _poll(session: ClientSession, tg: Any) -> None:
    """One long-poll loop. Several run at once so an item is never kept waiting."""
    failures = 0
    while True:
        try:
            # A hung poll must not sit for minutes while deliveries expire in the inbox.
            with anyio.fail_after(POLL_WAIT_S + 15):
                result = await session.call_tool(
                    "endpoint_inbox_next", {"wait_s": POLL_WAIT_S}, read_timeout_seconds=40
                )
            data = _result_json(result)
            failures = 0
        except Exception as e:
            if "relay_too_many_polls" in str(e):
                # Polls left open by an earlier process still count until they
                # time out. Not a broken connection: wait one poll length.
                _log("relay busy with older polls; waiting")
                await anyio.sleep(POLL_WAIT_S)
                continue
            # One slow poll must not drop the connection: that would cancel
            # deliveries in flight. Reconnect only after repeated failures.
            failures += 1
            if failures >= POLL_FAILURES_BEFORE_RECONNECT:
                raise
            _log(f"poll failed ({_describe_error(e)}); retrying")
            await anyio.sleep(1)
            continue
        item = data.get("item") if isinstance(data, dict) and "item" in data else data
        if item:
            tg.start_soon(_handle_item, session, item)


async def serve() -> None:
    """Poll the relay inbox forever; reconnect after any connection failure."""
    global _background
    async with anyio.create_task_group() as background:
        _background = background
        from harness.traffic import channel

        channel.BACKGROUND = background
        for order_id in stages.unfinished_orders():
            _log(f"resuming order {order_id} after a restart")
            background.start_soon(_guarded, tools.resume_order, order_id)
        background.start_soon(_guarded, stages.hotfix_watch)
        await _serve_forever()


async def _serve_forever() -> None:
    backoff = 1
    while True:
        try:
            async with connect() as session:
                _log("connected to Sim Hours relay; polling inbox")
                backoff = 1
                async with anyio.create_task_group() as tg:
                    for _ in range(POLLERS):
                        tg.start_soon(_poll, session, tg)
        except Exception as e:
            _log(f"relay connection lost ({_describe_error(e)}); retrying in {backoff}s")
            await anyio.sleep(backoff)
            backoff = min(backoff * 2, 30)


async def list_tools() -> None:
    """Print the relay's tools and their input schemas (uses no health checks)."""
    async with connect() as session:
        result = await session.list_tools()
        for tool in result.tools:
            print(f"## {tool.name}")
            if tool.description:
                print(tool.description)
            print(json.dumps(tool.input_schema, indent=2))
            if getattr(tool, "output_schema", None):
                print("output:", json.dumps(tool.output_schema, indent=2))
            print()
