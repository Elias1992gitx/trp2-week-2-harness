"""World MCP client: view, ask_person, mark_build_complete, report_change_live, scenario services.

For now it only discovers the world's tools: when an order arrives, it lists the
tools at world.mcp_url and saves their names and schemas to docs/world-tools/,
so the pipeline can be built against the real names. Tokens are never written
or logged.
"""

import contextlib
import json
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from harness.traffic import idempotency

DOCS_DIR = Path("docs/world-tools")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


@contextlib.asynccontextmanager
async def connect(mcp_url: str, token: str) -> AsyncIterator[ClientSession]:
    """Open an MCP session to a run's world with one of its tokens."""
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http:
        async with streamable_http_client(mcp_url, http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def _tool_record(tool: Any) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description or "",
        "input_schema": tool.input_schema,
        "output_schema": getattr(tool, "output_schema", None),
    }


def _write_docs(name: str, tools: list[dict[str, Any]]) -> Path:
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80] or "unknown"
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / f"{name}.json").write_text(json.dumps(tools, indent=2) + "\n")
    lines = [f"# World tools ({name})", "", f"Listed {time.strftime('%Y-%m-%d %H:%M:%S')}.", ""]
    for t in tools:
        lines += [f"## `{t['name']}`", "", t["description"], "", "Input:", "", "```json"]
        lines += [json.dumps(t["input_schema"], indent=2), "```", ""]
        if t["output_schema"]:
            lines += ["Output:", "", "```json", json.dumps(t["output_schema"], indent=2), "```", ""]
    path = DOCS_DIR / f"{name}.md"
    path.write_text("\n".join(lines))
    return path


def _note(order_id: str, note: str) -> None:
    store = idempotency.store()
    order = store.get("orders", order_id)
    if order is not None:
        order["note"] = note
        store.put("orders", order_id, order)


async def discover(order_id: str) -> list[dict[str, Any]] | None:
    """List the world's tools for an order and save them. Never raises."""
    store = idempotency.store()
    world = store.get("worlds", order_id) or {}
    order = store.get("orders", order_id) or {}
    url, token = world.get("mcp_url") or "", world.get("factory_token") or ""
    if not url.startswith("http") or not token:
        _log(f"order {order_id}: no reachable world; tool discovery skipped")
        return None
    known = DOCS_DIR / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', order.get('run_id') or order_id)[:80] or 'unknown'}.json"
    if known.exists():  # same run (a change order): the tools are already listed
        return json.loads(known.read_text())
    try:
        async with connect(url, token) as session:
            listed = (await session.list_tools()).tools
    except Exception as e:  # type only: messages can echo URLs
        _log(f"order {order_id}: world tool discovery failed ({type(e).__name__})")
        _note(order_id, "Order received; could not reach the world yet.")
        return None
    tools = [_tool_record(t) for t in listed]
    path = _write_docs(order.get("run_id") or order_id, tools)
    _log(f"order {order_id}: {len(tools)} world tools saved to {path}")
    _note(order_id, f"Order received; {len(tools)} world tools discovered.")
    return tools
