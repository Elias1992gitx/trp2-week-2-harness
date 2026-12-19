"""The generated-product path end to end, with fake models and a fake world (no network, no cost).

submit_order -> interview -> mold -> implement + examine -> gate -> commit -> live,
then a delivery, a webhook and a change order through the same front door.
"""

import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.factory import models
from harness.frontdoor import tools
from harness.world import client as world_client

pytestmark = pytest.mark.anyio

TOOLS = [
    ("view", {"type": "object", "properties": {}}),
    ("ask_person", {"type": "object", "properties": {"persona_id": {"type": "string"}, "question": {"type": "string"}}}),
    ("helpdesk_get_ticket", {"type": "object", "properties": {"ticket_id": {"type": "string"}}, "required": ["ticket_id"]}),
    ("helpdesk_reply", {"type": "object", "properties": {"ticket_id": {"type": "string"}, "text": {"type": "string"},
                                                          "idempotency_key": {"type": "string"}}}),
    ("payments_credit", {"type": "object", "properties": {"order_id": {"type": "string"}, "amount": {"type": "integer"},
                                                           "idempotency_key": {"type": "string"}}}),
    ("mark_build_complete", {"type": "object", "properties": {}}),
    ("report_change_live", {"type": "object", "properties": {}}),
]

APP_V1 = '''
async def handle(delivery, svc):
    t = (delivery.get("payload") or {}).get("ticket_id")
    ticket = await svc.read("helpdesk_get_ticket", ticket_id=t)
    await svc.act("payments_credit", f"credit:{t}", order_id=ticket["order_id"], amount=500)
    await svc.act("helpdesk_reply", f"reply:{t}", ticket_id=t, text="C1: a 5.00 credit.")
    return {"status": "handled", "summary": "C1 credit 500"}

async def on_webhook(event_type, data, svc):
    svc.remember("last_webhook", event_type)
'''
APP_V2 = APP_V1.replace("amount=500", "amount=700").replace("C1 credit 500", "C1 credit 700")

CHECKS = {"checks": [
    {"name": "credit", "rules": ["C1"], "money": True,
     "delivery": {"kind": "ticket.created", "virtual_now": "2026-12-14T09:00:00+00:00", "payload": {"ticket_id": "T1", "order_id": "O1"}},
     "world": {"helpdesk_get_ticket": {"ticket_id": "T1", "order_id": "O1"}},
     "expect": {"status": ["handled"], "must_call": [{"tool": "payments_credit", "args": {"order_id": "O1"}}],
                "must_not_call": [], "money_max_cents": 700}},
    {"name": "impossible", "rules": [], "delivery": {"kind": "ticket.created", "payload": {"ticket_id": "T2"}},
     "expect": {"must_call": [{"tool": "judge"}]}},
]}

MOLD = {"product": "Box desk", "purpose": "credits", "timezone": "Europe/Dublin", "rules": [
    {"id": "C1", "title": "Credit", "rule": "credit 500", "params": {"cents": 500}, "applies_to": ["*"],
     "source": {"persona": "aoife", "quote": "5 euro"}, "default": False, "reason": "stated"}],
    "statuses": {"person": "with_person"}}


class World:
    def __init__(self):
        self.calls = []
        self.state = {"T9": {"ticket_id": "T9", "order_id": "O9"}}

    def connect(self, url, token):
        @contextlib.asynccontextmanager
        async def cm():
            listed = [SimpleNamespace(name=n, description=n, input_schema=s, output_schema=None) for n, s in TOOLS]

            async def call_tool(name, args):
                self.calls.append((name, dict(args), token))
                data = {"ok": True}
                if name == "view":
                    data = {"ok": True, "data": {"brief": "Larkspur-like box desk",
                                                 "personas": [{"id": "aoife", "name": "Aoife"}]}}
                elif name == "ask_person":
                    data = {"ok": True, "data": {"reply": "A 5 euro credit for a late box."}}
                elif name == "helpdesk_get_ticket":
                    data = {"ok": True, "data": {"status": "ok", "response": self.state.get(args.get("ticket_id"))}}
                return SimpleNamespace(is_error=False, structured_content=data, content=[])

            async def list_tools():
                return SimpleNamespace(tools=listed)

            yield SimpleNamespace(list_tools=list_tools, call_tool=call_tool)

        return cm()


def fake_models(monkeypatch, seen):
    async def complete(stage, system, user, **kw):
        seen.append((stage, user))
        if stage == "analyse":
            text = json.dumps({"aoife": ["When do you give a credit?"]})
        elif stage == "mold":
            m = dict(MOLD)
            if "change order" in user.lower() or "Change order" in user:
                m["rules"] = [dict(MOLD["rules"][0], rule="credit 700", params={"cents": 700})]
            text = json.dumps(m)
        elif stage == "examine":
            text = json.dumps(CHECKS)
        else:
            text = "```python\n" + (APP_V2 if "change order arrived" in user else APP_V1) + "```"
        return models.Completion(text, f"fake/{stage}", 10, 10, 0.0, 0.0)

    monkeypatch.setattr(models, "complete", complete)


def order(kind="new_product", oid="o-1", text="Build a box desk."):
    return {"order_id": oid, "run_id": "run-g", "kind": kind, "client_name": "Larkspur Pantry",
            "request_text": text, "virtual_now": "2026-12-14T07:00:00+00:00",
            "world": {"mcp_url": "https://world.example/mcp", "factory_token": "secret-f", "app_token": "secret-a"}}


async def test_generated_product_end_to_end(monkeypatch):
    world = World()
    monkeypatch.setattr(world_client, "connect", world.connect)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    seen = []
    fake_models(monkeypatch, seen)

    args = order()
    out = await tools.handle("submit_order", args)
    await tools.after_reply("submit_order", args, out)
    status = await tools.handle("order_status", {"order_id": "o-1", "run_id": "run-g"}, "run-g")
    assert status["state"] == "live", status
    pid = status["release"]["product_id"]

    # The mold, conversation, checks, gate record and product commit exist.
    assert Path("molds").exists() and any(Path("molds").rglob("1.0.0.json"))
    assert "When do you give a credit?" in Path("conversations/run-g.md").read_text()
    gate = json.loads(next(Path("gate").glob("*1.0.0.json")).read_text())
    assert gate["passed"] == gate["total"] == 1
    assert [c["name"] for c in gate["checks_set_aside"]] == ["impossible"]
    # The builder never saw the examiner's checks.
    assert not any("money_max_cents" in u for s, u in seen if s in ("implement", "repair"))
    # Released with its commit; built and gated under the factory token only.
    done = [c for c in world.calls if c[0] == "mark_build_complete"]
    assert done and done[0][1]["release"]["commit_sha"]

    # A delivery is served by the generated app with the app token; money moves once per key.
    d = {"request_id": "r1", "run_id": "run-g", "product_id": pid, "kind": "ticket.created",
         "virtual_now": "2026-12-14T09:00:00+00:00", "payload": {"ticket_id": "T9", "order_id": "O9"}}
    first = await tools.handle("deliver", d, "run-g")
    await tools.handle("deliver", dict(d, request_id="r2"), "run-g")
    assert first["status"] == "handled" and first["served_by_version"] == "1.0.0"
    credits = [c for c in world.calls if c[0] == "payments_credit"]
    assert len(credits) == 1 and credits[0][2] == "secret-a" and credits[0][1]["amount"] == 500
    assert credits[0][1]["idempotency_key"]

    # Hotfix: rebuilt in this process and switched without a restart; the next delivery uses it.
    from harness.factory import stages
    await stages.hotfix(pid, "fixes from the shift")
    d_hf = dict(d, request_id="r-hf", payload={"ticket_id": "T9", "order_id": "O9"})
    assert (await tools.handle("deliver", d_hf, "run-g"))["served_by_version"] == "1.0.1"
    assert len([c for c in world.calls if c[0] == "payments_credit"]) == 1  # same ticket: no second credit

    # Change order: a new version, gated, switched live, reported.
    ch = order(kind="change", oid="o-2", text="Change order: the credit is now 7 euro.")
    ch["product_id"] = pid
    out = await tools.handle("submit_order", ch)
    await tools.after_reply("submit_order", ch, out)
    d3 = dict(d, request_id="r3", payload={"ticket_id": "T10", "order_id": "O10"})
    world.state["T10"] = {"ticket_id": "T10", "order_id": "O10"}
    third = await tools.handle("deliver", d3, "run-g")
    assert third["served_by_version"] == "1.1.0"  # 1.0.1 -> next minor
    assert [c for c in world.calls if c[0] == "payments_credit"][-1][1]["amount"] == 700
    assert any(c[0] == "report_change_live" and c[1].get("commit_sha") for c in world.calls)
    for f in Path(".").rglob("*"):
        if f.is_file() and f.suffix in (".json", ".jsonl", ".md", ".py"):
            assert "secret-" not in f.read_text(errors="ignore"), f
