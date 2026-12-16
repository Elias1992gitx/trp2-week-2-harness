"""World tool discovery tests: a fake world session, no network.

Run: uv run pytest
"""

import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.frontdoor import tools
from harness.traffic import idempotency
from harness.world import client as world_client

pytestmark = pytest.mark.anyio

TOKEN = "secret-factory-token"


def order_args(order_id="o-1", mcp_url="https://world.example/mcp"):
    return {
        "order_id": order_id,
        "run_id": "run/1",
        "kind": "new_product",
        "client_name": "Test shop",
        "request_text": "Build a returns desk.",
        "virtual_now": "2026-12-13T18:00:00-05:00",
        "world": {"mcp_url": mcp_url, "factory_token": TOKEN, "app_token": "secret-app-token"},
    }


class FakeWorld:
    def __init__(self):
        self.opened_with = []
        self.calls = []

    def connect(self, url, token):
        self.opened_with.append((url, token))

        @contextlib.asynccontextmanager
        async def cm():
            tool = SimpleNamespace(
                name="view",
                description="Read the brief.",
                input_schema={"type": "object", "properties": {"what": {"type": "string"}}},
                output_schema=None,
            )
            async def call_tool(name, args):
                self.calls.append((name, args))
                return SimpleNamespace(is_error=False, structured_content={"ok": True}, content=[])

            yield SimpleNamespace(
                list_tools=_async(SimpleNamespace(tools=[tool])), call_tool=call_tool
            )

        return cm()


def _async(value):
    async def f():
        return value

    return f


async def test_discovery_saves_tools_without_tokens(monkeypatch):
    world = FakeWorld()
    monkeypatch.setattr(world_client, "connect", world.connect)
    args = order_args()
    out = await tools.handle("submit_order", args)
    await tools.after_reply("submit_order", args, out)

    assert set(world.opened_with) == {("https://world.example/mcp", TOKEN)}
    saved = json.loads(Path("docs/world-tools/run_1.json").read_text())
    assert [t["name"] for t in saved] == ["view"]
    for f in Path("docs/world-tools").iterdir():
        assert "secret" not in f.read_text()
    status = await tools.handle("order_status", {"order_id": "o-1"})
    assert status["state"] == "live"


async def test_repeat_order_discovers_once(monkeypatch):
    world = FakeWorld()
    monkeypatch.setattr(world_client, "connect", world.connect)
    args = order_args()
    for _ in range(2):
        out = await tools.handle("submit_order", args)
        await tools.after_reply("submit_order", args, out)
    # one list_tools + one mark_build_complete, not repeated for the second order
    assert len(world.opened_with) == 2
    assert [name for name, _ in world.calls] == ["mark_build_complete"]


async def test_placeholder_world_is_skipped(monkeypatch):
    world = FakeWorld()
    monkeypatch.setattr(world_client, "connect", world.connect)
    args = order_args(mcp_url="check-mcp_url")
    out = await tools.handle("submit_order", args)
    await tools.after_reply("submit_order", args, out)
    assert world.opened_with == []
    assert not Path("docs/world-tools").exists()


async def test_unreachable_world_does_not_raise(monkeypatch):
    def broken(url, token):
        raise ConnectionError(f"cannot reach {url}")

    monkeypatch.setattr(world_client, "connect", broken)
    args = order_args()
    out = await tools.handle("submit_order", args)
    await tools.after_reply("submit_order", args, out)
    order = idempotency.store().get("orders", "run/1/o-1")
    assert order["state"] == "failed"
    assert "Build failed" in order["note"]


async def test_other_tools_start_no_background_work(monkeypatch):
    world = FakeWorld()
    monkeypatch.setattr(world_client, "connect", world.connect)
    await tools.after_reply("describe", {}, {"contract_version": "1"})
    assert world.opened_with == []
