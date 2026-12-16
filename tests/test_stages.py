"""Order pipeline tests: build, go live, change order, restart. Fake world, no network.

Run: uv run pytest
"""

import contextlib
from types import SimpleNamespace

import pytest

from harness.deploy import registry
from harness.frontdoor import tools
from harness.world import client as world_client

pytestmark = pytest.mark.anyio


class FakeWorld:
    def __init__(self):
        self.calls = []

    def connect(self, url, token):
        @contextlib.asynccontextmanager
        async def cm():
            async def list_tools():
                return SimpleNamespace(tools=[])

            async def call_tool(name, args):
                self.calls.append((name, args))
                return SimpleNamespace(is_error=False, structured_content={"ok": True}, content=[])

            yield SimpleNamespace(list_tools=list_tools, call_tool=call_tool)

        return cm()


@pytest.fixture
def world(monkeypatch):
    w = FakeWorld()
    monkeypatch.setattr(world_client, "connect", w.connect)
    return w


def order(order_id, kind="new_product", product_id=None):
    args = {
        "order_id": order_id,
        "run_id": "run-1",
        "kind": kind,
        "world": {"mcp_url": "https://world.example/mcp", "factory_token": "t"},
    }
    if product_id:
        args["product_id"] = product_id
    return args


async def place(args):
    out = await tools.handle("submit_order", args)
    await tools.after_reply("submit_order", args, out)
    return out


PID = "o-1--run-1"  # the product id submit_order gives a new product in run-1


async def test_new_product_goes_live_and_marks_build_complete(world):
    await place(order("o-1"))
    status = await tools.handle("order_status", {"order_id": "o-1"})
    assert status["state"] == "live"
    assert status["release"]["version"] == "1.0.0"
    name, args = world.calls[0]
    assert name == "mark_build_complete"
    assert args["order_id"] == "o-1"
    assert args["release"]["version"] == "1.0.0"
    assert "webhook_url" not in args["release"]  # relay: webhooks come via the inbox


async def test_deliver_after_build_is_handled_by_live_version(world):
    await place(order("o-1"))
    out = await tools.handle(
        "deliver", {"product_id": PID, "request_id": "r-1", "kind": "ticket.created", "payload": {}}
    )
    assert out["status"] == "handled"
    assert out["served_by_version"] == "1.0.0"


async def test_change_order_switches_version_and_reports_live(world):
    await place(order("o-1"))
    await place(order("c-1", kind="change", product_id=PID))
    status = await tools.handle("order_status", {"order_id": "c-1"})
    assert status["state"] == "live"
    assert status["release"]["version"] == "1.1.0"
    assert world.calls[-1] == ("report_change_live", {"order_id": "c-1", "version": "1.1.0"})
    out = await tools.handle("deliver", {"product_id": PID, "request_id": "r-2", "payload": {}})
    assert out["served_by_version"] == "1.1.0"


async def test_live_version_survives_restart(world):
    await place(order("o-1"))
    registry.reset()  # as after a worker restart
    out = await tools.handle("deliver", {"product_id": PID, "request_id": "r-3", "payload": {}})
    assert out["served_by_version"] == "1.0.0"


async def test_world_refusal_marks_order_failed(monkeypatch):
    w = FakeWorld()

    def connect(url, token):
        @contextlib.asynccontextmanager
        async def cm():
            async def list_tools():
                return SimpleNamespace(tools=[])

            async def call_tool(name, args):
                return SimpleNamespace(
                    is_error=False,
                    structured_content={"ok": False, "error": "bad_release"},
                    content=[],
                )

            yield SimpleNamespace(list_tools=list_tools, call_tool=call_tool)

        return cm()

    monkeypatch.setattr(world_client, "connect", connect)
    monkeypatch.setattr("harness.factory.stages.anyio.sleep", _no_sleep)
    await place(order("o-1"))
    status = await tools.handle("order_status", {"order_id": "o-1"})
    assert status["state"] == "failed"


async def _no_sleep(s):
    return None
