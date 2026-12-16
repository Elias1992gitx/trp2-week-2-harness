"""Factory contract v1 tool tests: submit_order, order_status, deliver.

Run: uv run pytest
"""

import json

import anyio
import pytest

from harness.deploy import registry
from harness.frontdoor import tools

pytestmark = pytest.mark.anyio

ORDER = {
    "order_id": "ord_1",
    "run_id": "run_1",
    "kind": "new_product",
    "client_name": "Halden Trail",
    "request_text": "Build a refund desk.",
    "virtual_now": "2026-12-13T23:00:00Z",
    "world": {"mcp_url": "https://world.example/mcp", "factory_token": "secret-f", "app_token": "secret-a"},
}


def delivery(request_id="req_1", product_id="ord_1"):
    return {
        "product_id": product_id,
        "request_id": request_id,
        "kind": "ticket.created",
        "virtual_now": "2026-12-14T13:00:00Z",
        "payload": {"ticket_id": "T1", "order_id": "HT-1"},
    }


# submit_order --------------------------------------------------------------


async def test_submit_order_accepts_with_product_id():
    out = await tools.handle("submit_order", ORDER)
    assert out["accepted"] is True
    assert out["product_id"].startswith("ord_1--")  # one product per run


async def test_same_order_id_in_a_new_run_is_a_new_order():
    first = await tools.handle("submit_order", ORDER)
    second = await tools.handle("submit_order", {**ORDER, "run_id": "run-2"})
    assert first["product_id"] != second["product_id"]
    assert await tools.handle("order_status", {"order_id": "ord_1"}, "run-2") == {
        "state": "queued", "note": "Order received; build pipeline not started yet."}


async def test_same_order_id_twice_is_one_order():
    first = await tools.handle("submit_order", ORDER)
    again = await tools.handle("submit_order", {**ORDER, "request_text": "something else"})
    assert again == first
    status = await tools.handle("order_status", {"order_id": "ord_1"})
    assert status["state"] == "queued"


async def test_change_order_keeps_its_product_id():
    await tools.handle("submit_order", ORDER)
    change = {**ORDER, "order_id": "ord_2", "kind": "change", "product_id": "ord_1"}
    out = await tools.handle("submit_order", change)
    assert out == {**out, "accepted": True, "product_id": "ord_1"}


async def test_change_order_without_product_id_is_refused():
    with pytest.raises(tools.ToolError) as e:
        await tools.handle("submit_order", {**ORDER, "kind": "change"})
    assert e.value.code == "invalid_request"


async def test_order_without_order_id_is_refused():
    with pytest.raises(tools.ToolError):
        await tools.handle("submit_order", {k: v for k, v in ORDER.items() if k != "order_id"})


async def test_submit_order_answers_fast():
    start = anyio.current_time()
    await tools.handle("submit_order", ORDER)
    assert anyio.current_time() - start < 1  # contract: within 10 s


# order_status --------------------------------------------------------------


async def test_order_status_returns_only_contract_fields():
    await tools.handle("submit_order", ORDER)
    status = await tools.handle("order_status", {"order_id": "ord_1"})
    assert status["state"] in tools.ORDER_STATES
    assert set(status) <= {"state", "stage", "note", "release"}


async def test_order_status_never_leaks_tokens():
    await tools.handle("submit_order", ORDER)
    status = await tools.handle("order_status", {"order_id": "ord_1"})
    assert "secret" not in json.dumps(status)


async def test_unknown_order_status_is_an_error():
    with pytest.raises(tools.ToolError) as e:
        await tools.handle("order_status", {"order_id": "nope"})
    assert e.value.code == "unknown_order"


# deliver -------------------------------------------------------------------


async def test_deliver_without_live_version_is_rejected():
    out = await tools.handle("deliver", delivery())
    assert out["request_id"] == "req_1"
    assert out["status"] == "rejected"


async def test_deliver_goes_to_live_version_and_names_it():
    async def app(args):
        return {"status": "handled", "summary": "refunded"}

    registry.register("ord_1", "1.0.0", app)
    registry.set_live("ord_1", "1.0.0")
    out = await tools.handle("deliver", delivery())
    assert out == {"request_id": "req_1", "status": "handled", "served_by_version": "1.0.0", "summary": "refunded"}


async def test_same_request_id_twice_runs_the_app_once():
    calls = []

    async def app(args):
        calls.append(args["request_id"])
        return {"status": "handled"}

    registry.register("ord_1", "1.0.0", app)
    registry.set_live("ord_1", "1.0.0")
    first = await tools.handle("deliver", delivery())
    again = await tools.handle("deliver", delivery())
    assert again == first and calls == ["req_1"]


async def test_concurrent_repeat_runs_the_app_once():
    calls = []

    async def slow_app(args):
        calls.append(1)
        await anyio.sleep(0.2)
        return {"status": "handled"}

    registry.register("ord_1", "1.0.0", slow_app)
    registry.set_live("ord_1", "1.0.0")
    results = []

    async def call():
        results.append(await tools.handle("deliver", delivery()))

    async with anyio.create_task_group() as tg:
        tg.start_soon(call)
        tg.start_soon(call)
    assert len(calls) == 1 and results[0] == results[1]


async def test_switch_mid_traffic_serves_new_version():
    async def v1(args):
        return {"status": "handled"}

    async def v2(args):
        return {"status": "handled"}

    registry.register("ord_1", "1.0.0", v1)
    registry.register("ord_1", "1.1.0", v2)
    registry.set_live("ord_1", "1.0.0")
    a = await tools.handle("deliver", delivery("r1"))
    registry.set_live("ord_1", "1.1.0")
    b = await tools.handle("deliver", delivery("r2"))
    assert (a["served_by_version"], b["served_by_version"]) == ("1.0.0", "1.1.0")


async def test_summary_is_capped_at_2000_chars():
    async def app(args):
        return {"status": "handled", "summary": "x" * 5000}

    registry.register("ord_1", "1.0.0", app)
    registry.set_live("ord_1", "1.0.0")
    out = await tools.handle("deliver", delivery())
    assert len(out["summary"]) == 2000


async def test_deliveries_are_logged_without_payload(tmp_path):
    await tools.handle("deliver", delivery(), run_id="run_1")
    line = json.loads((tmp_path / "deliveries" / "run_1.jsonl").read_text().splitlines()[0])
    assert line["request_id"] == "req_1" and line["status"] == "rejected"
    assert "payload" not in line
