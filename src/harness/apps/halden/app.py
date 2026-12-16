"""The Halden Trail refund desk: one ticket in, the policy's decision carried out once.

deliver(ticket.created) -> read ticket + order -> policy.decide -> act:
  refund/credit at or under the limit: pay, reply, solved            (handled)
  above the limit: request approval in #refund-approvals, note        (deferred)
    approval.decided webhook (approved) -> pay, reply, solved; a repeat changes nothing
  late return: offer credit or exchange, waiting on customer          (handled)
  replacement first for defects; out of stock -> refund in full       (handled)
  decline / ask (R9) / hand to a person (R11)                         (handled)

Every money call's idempotency key comes from the ticket and line, so a re-sent
ticket, a retried delivery or a duplicate approval never pays twice. The ticket's
first decision is stored and returned again for a repeat.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any

from harness.apps.halden import policy as pol
from harness.apps.halden.reader import read
from harness.apps.halden.services import (
    ServiceError,
    Services,
    count_returns,
    order_ids,
    to_order,
    to_ticket,
)
from harness.traffic import idempotency

APPROVAL_CHANNEL = "refund-approvals"  # the team calls it #refund-approvals; the tool takes the bare name
APPROVAL_CHANNELS = [APPROVAL_CHANNEL, "#refund-approvals"]
SIGNATURE = "Halden Trail Support"
RULE_TEXT = {
    "R1": "R1 (30-day return window)",
    "R2": "R2 (late returns)",
    "R3": "R3 (defects, 1 year)",
    "R4": "R4 (final sale)",
    "R5": "R5 (shipping and label)",
    "R6": "R6 (refund cap)",
    "R7": "R7 (incomplete returns)",
    "R8": "R8 (gifts)",
    "R9": "R9 (identification)",
    "R10": "R10 (approval)",
    "R11": "R11 (hand to a person)",
    "R12": "R12 (kits)",
}
STATUS = {  # helpdesk 2.0 names first, then 1.0
    "solved": ["solved"],
    "waiting": ["waiting_on_customer", "pending"],
    "person": ["with_person", "open"],
}

def _approval_id(out: Any) -> str:
    if isinstance(out, dict):
        for k in ("approval_id", "id"):
            if out.get(k):
                return str(out[k])
        for v in out.values():
            found = _approval_id(v)
            if found:
                return found
    return ""


# One app per (product, version); webhooks find it by run.
_apps: dict[str, "HaldenApp"] = {}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def app_for_run(run_id: str | None) -> "HaldenApp | None":
    live = [a for a in _apps.values() if a.run_id == run_id] if run_id else []
    if not live:
        live = list(_apps.values())
    return max(live, key=lambda a: a.policy.version) if live else None


class HaldenApp:
    def __init__(self, product_id: str, order_id: str, version: str, policy: pol.Policy) -> None:
        self.product_id = product_id
        self.order_id = order_id  # the new-product order: its world and tokens
        self.version = version
        self.policy = policy
        world = idempotency.store().get("worlds", order_id) or {}
        order = idempotency.store().get("orders", order_id) or {}
        self.run_id = order.get("run_id")
        from harness.apps.halden.services import load_schemas

        self.services = Services(world.get("mcp_url", ""), world.get("app_token", ""), load_schemas(self.run_id))
        _apps[f"{product_id}@{version}"] = self

    def _k(self, key: str) -> str:
        """Store keys are per run: ticket and approval ids can repeat in a new run."""
        return f"{self.run_id}/{key}" if self.run_id else key

    # ---- deliveries ----------------------------------------------------------

    async def __call__(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = args.get("kind") or ""
        payload = args.get("payload") or {}
        if kind.startswith("schedule."):
            return {"status": "handled", "summary": f"{kind}: nothing scheduled for the refund desk."}
        ticket_id = str(payload.get("ticket_id") or "")
        if not ticket_id:
            return {"status": "rejected", "summary": "No ticket_id in the payload."}

        async def handle() -> dict[str, Any]:
            return await self._ticket(ticket_id, str(payload.get("order_id") or ""), args.get("virtual_now"))

        # The same ticket twice (a re-sent request under a new id) gets the first decision.
        return await idempotency.once("halden_ticket", self._k(ticket_id), handle)

    async def _ticket(self, ticket_id: str, order_hint: str, virtual_now: Any) -> dict[str, Any]:
        s = self.services
        ticket = to_ticket(await s.call("get_ticket", ticket_id=ticket_id))
        if ticket.get("merged_into"):
            return {"status": "handled", "summary": f"Ticket merged into {ticket['merged_into']}; nothing to do."}

        order, identified = await self._find_order(ticket, order_hint)
        returns = 0
        customer = ticket.get("customer_id") or (order.customer_id if order else None)
        if order is not None and customer and s.has("customer_returns"):
            try:
                returns = count_returns(await s.call("customer_returns", customer=customer, days=90))
            except ServiceError as e:
                _log(f"ticket {ticket_id}: returns count unavailable ({e.code})")
        reading = read(f"{ticket.get('subject', '')}\n{ticket.get('text', '')}", order)
        decision = pol.decide(order, reading, virtual_now or "", self.policy, returns, identified)
        _log(f"ticket {ticket_id}: {decision.kind} {pol.money(decision.amount)} {','.join(decision.rules)}"
             f"{' needs approval' if decision.needs_approval else ''} (policy v{self.policy.version})")
        return await self._act(ticket_id, ticket, order, reading, decision)

    async def _find_order(self, ticket: dict[str, Any], hint: str) -> tuple[pol.Order | None, bool]:
        """R9: an order number, or an email that matches an order."""
        s = self.services
        oid = hint or ticket.get("order_id") or ""
        if oid:
            try:
                order = to_order(await s.call("get_order", order_id=oid))
                if order and order.lines:
                    return order, True
            except ServiceError as e:
                if e.code in ("order_unknown", "not_found", "unknown_order", "no_such_order", "order_not_found"):
                    pass
                else:
                    raise
        email = ticket.get("email")
        if email and s.has("find_orders"):
            try:
                ids = order_ids(await s.call("find_orders", query=email))
            except ServiceError:
                ids = []
            orders = []
            for i in ids[:5]:
                o = to_order(await s.call("get_order", order_id=i))
                if o and (not o.email or o.email.lower() == email.lower()):
                    orders.append(o)
            if len(orders) == 1:
                return orders[0], True
            if len(orders) > 1:
                # several orders: take the one the message names, else ask
                text = ticket.get("text", "").lower()
                named = [o for o in orders if read(text, o).line_ids]
                if len(named) == 1:
                    return named[0], True
        return None, False

    # ---- carrying out a decision --------------------------------------------

    async def _act(self, ticket_id: str, ticket: dict[str, Any], order: pol.Order | None,
                   reading: pol.Reading, d: pol.Decision) -> dict[str, Any]:
        rules = ", ".join(RULE_TEXT[r] for r in d.rules)
        oid = order.order_id if order else ""
        summary = f"{d.kind} {pol.money(d.amount)} on {oid or 'no order'} per {', '.join(d.rules)}"

        if d.kind == "handoff":
            await self._note(ticket_id, f"Handed to a person per R11: {d.reason}. No refund decision taken.")
            await self._reply(ticket_id, "Thank you for telling us. We have passed your request to a member of our team, "
                              f"who will contact you personally. This follows our returns policy {rules}.")
            await self._status(ticket_id, "person")
            return {"status": "handled", "summary": f"Handed to a person (R11: {d.reason})."}

        if d.kind == "ask":
            await self._reply(ticket_id, "We would like to help with your return. Please send us your order number, "
                              f"or the email address used for the order. This follows our returns policy {rules}.")
            await self._status(ticket_id, "waiting")
            return {"status": "handled", "summary": "Asked for the order number or order email (R9)."}

        if d.kind == "decline":
            why = {"R4": "final-sale items cannot be returned unless defective",
                   "R2": "the return is outside the 60-day return period"}
            reason = why.get(d.rules[0], "the item is not unused and in its original condition")
            await self._reply(ticket_id, f"We are sorry, but we cannot accept this return: {reason}. "
                              f"This follows our returns policy {rules}.")
            await self._status(ticket_id, "solved")
            return {"status": "handled", "summary": f"Declined per {', '.join(d.rules)}."}

        if d.kind == "offer_credit":
            await self._reply(ticket_id, f"Your return is outside the full-refund window, so we can offer store credit of "
                              f"{pol.money(d.amount)} or an exchange instead of a refund. Please reply to tell us "
                              f"which you prefer. This follows our returns policy {rules}.")
            await self._status(ticket_id, "waiting")
            return {"status": "handled", "summary": f"Offered store credit {pol.money(d.amount)} or an exchange ({', '.join(d.rules)})."}

        if d.kind == "exchange":
            # The exchange service needs the new item's sku: ask which item or size they want.
            await self._reply(ticket_id, "We can exchange your item. Please reply with the item and size you would "
                              f"like instead, and we will send it. This follows our returns policy {rules}.")
            await self._status(ticket_id, "waiting")
            return {"status": "handled", "summary": f"Exchange offered; asked which item ({', '.join(d.rules)})."}

        if d.kind == "replace":
            in_stock = await self._replace(ticket_id, oid, d)
            if in_stock:
                await self._reply(ticket_id, "We are sorry the item was faulty. We are sending you a replacement, with a "
                                  f"free return label for the faulty one. This follows our returns policy {rules}.")
                await self._status(ticket_id, "solved")
                return {"status": "handled", "summary": f"Replacement sent with a free label ({', '.join(d.rules)})."}
            # Out of stock: refund the item in full (plus original shipping), approval if above the limit.
            d.kind = "credit" if order and order.gift else "refund"
            for a in d.actions:
                if a.kind == "replace":
                    a.kind = d.kind
            summary = f"{d.kind} {pol.money(d.amount)} on {oid} per {', '.join(d.rules)} (replacement out of stock)"

        # refund or credit
        plan = self._money_plan(ticket_id, order, reading, d)
        if d.needs_approval:
            return await self._ask_approval(ticket_id, oid, d, plan, summary)
        await self._pay(plan)
        await self._reply(ticket_id, self._paid_text(d))
        await self._status(ticket_id, "solved")
        return {"status": "handled", "summary": summary}

    async def _replace(self, ticket_id: str, oid: str, d: pol.Decision) -> bool:
        s = self.services
        if not s.has("replacement"):
            return False
        for a in d.actions:
            if a.kind != "replace":
                continue
            try:
                out = await s.call("replacement", order_id=oid, line_id=a.line_id,
                                   idempotency_key=f"replace:{ticket_id}:{a.line_id}",
                                   reason=f"Defect replacement per {', '.join(a.rules)}")
            except ServiceError as e:
                if "stock" in e.code.lower():
                    return False
                raise
            text = str(out).lower()
            if "out_of_stock" in text or "out of stock" in text or (isinstance(out, dict) and out.get("in_stock") is False):
                return False
        if s.has("label"):
            for a in d.actions:
                if a.kind != "replace":
                    continue
                try:
                    await s.call("label", order_id=oid, line_id=a.line_id, free=True,
                                 idempotency_key=f"label:{ticket_id}:{a.line_id}")
                except ServiceError as e:
                    _log(f"ticket {ticket_id}: label not created ({e.code})")
        return True

    def _money_plan(self, ticket_id: str, order: pol.Order | None, reading: pol.Reading,
                    d: pol.Decision) -> list[dict[str, Any]]:
        """One call per order line (the services pay per line), each with a key from the
        ticket and line, so any repeat is recognised. Shipping is the SHIP line (R5)."""
        oid = order.order_id if order else ""
        op = "credit" if d.kind == "credit" else "refund"
        reason = f"{'Store credit' if op == 'credit' else 'Refund'} per {', '.join(d.rules)}"
        customer = order.customer_id if order else None
        lines = [a for a in d.actions if a.kind in ("refund", "credit", "replace") and a.amount > 0]
        shipping = order.shipping_fee if (reading.shop_error and order and order.shipping_line_id) else 0
        remaining = {l.line_id: l.remaining for l in (order.lines if order else [])}
        plan: list[dict[str, Any]] = []
        left = d.amount - shipping  # what the item lines carry (fee already taken off)
        for i, a in enumerate(lines):
            amount = a.amount if i < len(lines) - 1 else left
            amount = max(0, min(amount, left, remaining.get(a.line_id, amount)))
            left -= amount
            if amount > 0:
                plan.append({"op": op, "order_id": oid, "line_id": a.line_id, "amount": amount,
                             "customer": customer, "reason": reason,
                             "idempotency_key": f"{op}:{ticket_id}:{a.line_id}"})
        if shipping and order:
            plan.append({"op": op, "order_id": oid, "line_id": order.shipping_line_id, "amount": shipping,
                         "customer": customer, "reason": reason + " (original shipping)",
                         "idempotency_key": f"{op}:{ticket_id}:{order.shipping_line_id}"})
        return plan

    async def _pay(self, plan: list[dict[str, Any]]) -> None:
        for p in plan:
            args = {k: v for k, v in p.items() if k != "op"}
            await self.services.call(p["op"], **args)

    def _paid_text(self, d: pol.Decision) -> str:
        rules = ", ".join(RULE_TEXT[r] for r in d.rules)
        what = "store credit of" if d.kind == "credit" else "a refund of"
        to = "" if d.kind == "credit" else " to your original payment method"
        return f"We have issued {what} {pol.money(d.amount)}{to}. This follows our returns policy {rules}."

    async def _ask_approval(self, ticket_id: str, oid: str, d: pol.Decision, plan: list[dict[str, Any]],
                            summary: str) -> dict[str, Any]:
        out = None
        for channel in APPROVAL_CHANNELS:
            try:
                out = await self.services.call(
                    "request_approval", channel=channel, subject=ticket_id, amount=d.amount,
                    reason=f"Ticket {ticket_id}, order {oid}: {d.kind} {pol.money(d.amount)} per "
                           f"{', '.join(d.rules)}. Above the {pol.money(self.policy.approval_limit)} approval limit.",
                    idempotency_key=f"approval:{ticket_id}",
                )
                break
            except ServiceError as e:
                if e.code != "channel_unknown" or channel == APPROVAL_CHANNELS[-1]:
                    raise
        approval_id = _approval_id(out)
        record = {"ticket_id": ticket_id, "order_id": oid, "plan": plan, "text": self._paid_text(d),
                  "amount": d.amount, "rules": d.rules, "approval_id": approval_id, "done": False}
        store = idempotency.store()
        store.put("halden_pending", self._k(ticket_id), record)
        if approval_id:
            store.put("halden_approvals", self._k(approval_id), {"ticket_id": ticket_id})
        await self._note(ticket_id, f"Waiting for approval {approval_id or ''} in {APPROVAL_CHANNEL}: "
                                    f"{d.kind} {pol.money(d.amount)} per {', '.join(d.rules)}.")
        return {"status": "deferred", "summary": summary + f"; waiting for approval {approval_id}".rstrip()}

    # ---- webhooks ------------------------------------------------------------

    async def on_webhook(self, wtype: str, data: dict[str, Any]) -> None:
        if wtype != "approval.decided":
            return  # refund.settled and others: recorded by the front door only
        approval_id = str(data.get("approval_id") or "")
        store = idempotency.store()
        link = store.get("halden_approvals", self._k(approval_id)) if approval_id else None
        ticket_id = (link or {}).get("ticket_id") or str(data.get("subject") or "")
        if not ticket_id:
            return

        async def decide_once() -> dict[str, Any]:
            pending = store.get("halden_pending", self._k(ticket_id))
            if not pending or pending.get("done"):
                return {"skipped": True}
            decision = str(data.get("decision") or data.get("status") or "").lower()
            if decision == "approved":
                await self._pay(pending["plan"])
                await self._reply(ticket_id, pending["text"])
                await self._status(ticket_id, "solved")
            else:
                await self._note(ticket_id, f"Approval {approval_id} was {decision or 'not given'}; no refund made. "
                                            "Passed to a person to follow up.")
                await self._status(ticket_id, "person")
            pending["done"] = True
            pending["decision"] = decision
            store.put("halden_pending", self._k(ticket_id), pending)
            _log(f"ticket {ticket_id}: approval {approval_id} {decision}; carried out")
            return {"decision": decision}

        # A duplicate or reordered decision event runs once per ticket.
        await idempotency.once("halden_approval_done", self._k(ticket_id), decide_once)

    # ---- help desk helpers ---------------------------------------------------

    async def _reply(self, ticket_id: str, text: str) -> None:
        body = f"Hello,\n\n{text}\n\n{SIGNATURE}"
        key = f"reply:{ticket_id}:{hashlib.sha256(body.encode()).hexdigest()[:10]}"
        await self.services.call("reply", ticket_id=ticket_id, text=body, body=body, idempotency_key=key)

    async def _note(self, ticket_id: str, text: str) -> None:
        if not self.services.has("note"):
            return
        try:
            await self.services.call("note", ticket_id=ticket_id, text=text, body=text, note=text,
                                     idempotency_key=f"note:{ticket_id}:{hashlib.sha256(text.encode()).hexdigest()[:12]}")
        except ServiceError as e:
            _log(f"ticket {ticket_id}: note not added ({e.code})")

    async def _status(self, ticket_id: str, which: str) -> None:
        tool = self.services.tool_for("set_status")
        schema = self.services.schemas.get(tool or "") or {}
        allowed = ((schema.get("properties") or {}).get("status") or {}).get("enum")
        names = STATUS[which]
        status = next((n for n in names if not allowed or n in allowed), names[0])
        await self.services.call("set_status", ticket_id=ticket_id, status=status,
                                 idempotency_key=f"status:{ticket_id}:{status}")
