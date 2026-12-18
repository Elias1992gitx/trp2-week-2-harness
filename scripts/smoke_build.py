"""Smoke test of the stage loop with real models and a fake world (no Sim Hours run).

Builds a tiny made-up product, "smoke-desk", from a 3-rule mold and Halden's
tool listing: implement -> examine -> gate -> repair -> mutation test -> commit.
Every model call is a ledger row in ledger/smoke-desk.jsonl.
"""

import json
from pathlib import Path

import anyio
from dotenv import load_dotenv

load_dotenv()

from harness.factory import build, ledger  # noqa: E402

MOLD = {
    "product": "Smoke desk", "purpose": "Refund unused items within 30 days; everything else goes to a person.",
    "timezone": "America/New_York",
    "request_kinds": [{"kind": "ticket.created", "what": "a customer asks for a refund"}],
    "rules": [
        {"id": "S1", "title": "Window", "rule": "Unused items within 30 days of delivered_on (day 0) get a refund of the line's remaining amount less an 800 cent label fee.",
         "params": {"days": 30, "label_fee_cents": 800}, "applies_to": ["refund"], "source": {"persona": "ivy", "quote": "30 days, $8 label"}, "default": False, "reason": "stated"},
        {"id": "S2", "title": "Approval", "rule": "A refund above 25000 cents needs approval in channel refund-approvals first; reply that it is waiting.",
         "params": {"limit_cents": 25000, "channel": "refund-approvals"}, "applies_to": ["refund"], "source": {"persona": "tomas", "quote": "over $250 needs approval"}, "default": False, "reason": "stated"},
        {"id": "S3", "title": "Otherwise a person", "rule": "Anything else: add a note, set status with_person, no money.",
         "params": {}, "applies_to": ["*"], "source": None, "default": True, "reason": "safest when no rule applies"},
    ],
    "approvals": {"limit": 25000, "currency": "USD cents", "channel": "refund-approvals", "who": "tomas", "source": "tomas"},
    "replies": {"style": "short, names the rule", "signature": "Smoke Support", "must_name_rule": True},
    "statuses": {"solved": "solved", "waiting": "waiting_on_customer", "person": "with_person"},
    "handoff_to_person": ["anything not covered"], "scheduled_jobs": [], "services": [], "never": ["refund before approval"],
    "success": "routine refunds closed without a person", "open_questions": [],
}


async def main() -> None:
    tools = json.loads(Path("docs/world-tools/01a27f74-218d-720e-a7cd-b9483ef0447a.json").read_text())
    tools = [t for t in tools if t["name"].startswith(("helpdesk_get_ticket", "helpdesk_reply", "helpdesk_note",
                                                        "helpdesk_set_status", "payments_get_order", "payments_refund",
                                                        "teamchat_request_approval"))]
    before = ledger.total_cost()
    rel = await build.build_version(product_id="smoke-desk", version="1.0.0", mold=MOLD, tools=tools, samples={},
                                    run_id="smoke", order_id="smoke-order")
    print(json.dumps({k: rel["gate"][k] for k in ("passed", "total", "money_checks_run_twice", "rules_covered")}, indent=2))
    print("planted bugs:", json.dumps(rel["gate"]["planted_bugs"], indent=1))
    print(f"commit {rel['commit'][:10]}  cost of this smoke build: ${ledger.total_cost() - before:.4f}")


anyio.run(main)
