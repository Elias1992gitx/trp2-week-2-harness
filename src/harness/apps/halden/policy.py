"""Halden Trail returns policy (R1-R12) as plain code: same facts, same decision.

Money is in minor units (cents). Dates use US Eastern time. No I/O here: the app
reads the order and the ticket, this module decides, the app acts.
Version 1 is the brief's policy; version 2 is the holiday change order.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Policy:
    version: int = 1
    window_days: int = 30  # R1
    late_until_day: int = 60  # R2
    defect_days: int = 365  # R3
    label_fee: int = 800  # R5
    incomplete_pct: int = 15  # R7
    approval_limit: int = 25000  # R10: above, not at
    max_returns_90d: int = 3  # R11
    holiday_window_days: int | None = None  # change order: 45 days...
    holiday_from: tuple[int, int] = (11, 15)  # ...for orders delivered Nov 15...
    holiday_to: tuple[int, int] = (12, 31)  # ...to Dec 31
    late_credit_bonus_pct: int = 0  # change order: +10% on late-return credit

    def window_for(self, delivered: dt.date) -> int:
        if self.holiday_window_days is not None:
            start = dt.date(delivered.year, *self.holiday_from)
            end = dt.date(delivered.year, *self.holiday_to)
            if start <= delivered <= end:
                return self.holiday_window_days
        return self.window_days


POLICY_V1 = Policy()
POLICY_V2 = Policy(
    version=2, approval_limit=15000, holiday_window_days=45, late_credit_bonus_pct=10
)


@dataclass
class KitPart:
    name: str
    list_price: int


@dataclass
class Line:
    line_id: str
    name: str
    price_paid: int
    refunded: int = 0
    final_sale: bool = False
    kit_parts: list[KitPart] = field(default_factory=list)

    @property
    def remaining(self) -> int:
        return max(0, self.price_paid - self.refunded)


@dataclass
class Order:
    order_id: str
    email: str | None
    delivered: dt.date | None
    lines: list[Line]
    gift: bool = False
    shipping_fee: int = 0
    open_dispute: bool = False
    customer_id: str | None = None
    shipping_line_id: str | None = None  # the SHIP line, refunded on its own


@dataclass
class Reading:
    """What the customer's message says, as flags. Never amounts: those come from the order."""

    injury: bool = False
    legal: bool = False
    defect: bool = False
    damaged_on_arrival: bool = False
    wrong_item: bool = False
    used: bool = False
    incomplete: bool = False
    wants_exchange: bool = False
    declines_replacement: bool = False
    line_ids: list[str] = field(default_factory=list)  # lines the message is about
    kit_parts: dict[str, list[str]] = field(default_factory=dict)  # line_id -> parts returned

    @property
    def shop_error(self) -> bool:
        return self.defect or self.damaged_on_arrival or self.wrong_item


@dataclass
class LineAction:
    line_id: str
    kind: str  # refund | credit | offer_credit | replace | exchange | decline
    amount: int = 0  # money for refund/credit/offer; fallback refund for replace
    rules: list[str] = field(default_factory=list)


@dataclass
class Decision:
    kind: str  # refund | credit | offer_credit | replace | exchange | decline | ask | handoff
    rules: list[str]
    amount: int = 0  # total money moved (refund/credit) or offered
    actions: list[LineAction] = field(default_factory=list)
    needs_approval: bool = False
    reason: str = ""
    days: int | None = None


def eastern_date(when: str | dt.datetime | dt.date) -> dt.date:
    """The US Eastern calendar date of a virtual time or date string."""
    if isinstance(when, dt.date) and not isinstance(when, dt.datetime):
        return when
    if isinstance(when, str):
        text = when.strip().replace("Z", "+00:00")
        if len(text) == 10:
            return dt.date.fromisoformat(text)
        when = dt.datetime.fromisoformat(text)
    if when.tzinfo is None:
        return when.date()  # a naive time is already the shop's local time
    return when.astimezone(EASTERN).date()


def _rules(*names: str) -> list[str]:
    seen: list[str] = []
    for n in names:
        if n not in seen:
            seen.append(n)
    return sorted(seen, key=lambda r: int(r[1:]))


def _item_value(line: Line, reading: Reading, policy: Policy) -> tuple[int, list[str]]:
    """What the returned part of a line is worth before label fees (R12, R7, R6)."""
    rules: list[str] = []
    value = line.price_paid
    parts = reading.kit_parts.get(line.line_id) or []
    if line.kit_parts and parts and len(parts) < len(line.kit_parts):
        total_list = sum(p.list_price for p in line.kit_parts)
        part_list = sum(p.list_price for p in line.kit_parts if p.name in parts)
        if total_list > 0:
            value = (line.price_paid * part_list * 2 + total_list) // (total_list * 2)
            rules.append("R12")
    if reading.incomplete:
        value = value - (value * policy.incomplete_pct + 50) // 100
        rules.append("R7")
    if value > line.remaining:
        value = line.remaining
        rules.append("R6")
    return value, rules


def decide(
    order: Order | None,
    reading: Reading,
    virtual_now: str | dt.datetime,
    policy: Policy = POLICY_V1,
    returns_last_90d: int = 0,
    identified: bool = True,
) -> Decision:
    # R11 first: an injury or legal threat goes to a person whatever else is true.
    if reading.injury or reading.legal:
        why = "injury or safety incident" if reading.injury else "legal threat"
        return Decision("handoff", ["R11"], reason=why)
    # R9: no order number and no matching email -> ask, nothing else.
    if order is None or not identified:
        return Decision("ask", ["R9"], reason="order not identified")
    if order.open_dispute:
        return Decision("handoff", ["R11"], reason="open payment dispute")
    if returns_last_90d > policy.max_returns_90d:
        return Decision("handoff", ["R11"], reason=f"{returns_last_90d} returns in 90 days")
    if order.delivered is None:
        return Decision("handoff", ["R11"], reason="order has no delivery date")

    days = (eastern_date(virtual_now) - order.delivered).days
    lines = [l for l in order.lines if l.line_id in reading.line_ids] or order.lines
    window = policy.window_for(order.delivered)
    actions: list[LineAction] = []

    for line in lines:
        value, value_rules = _item_value(line, reading, policy)
        if reading.shop_error and days <= policy.defect_days:
            # R3 + R5: replacement first; fallback is a full refund incl. shipping.
            kind = "refund" if reading.declines_replacement else "replace"
            rules = (["R3"] if (reading.defect or reading.damaged_on_arrival) else []) + ["R5"]
            if order.gift:
                kind = "credit" if kind == "refund" else kind
                rules.append("R8")
            actions.append(LineAction(line.line_id, kind, value, rules + value_rules))
        elif line.final_sale:
            actions.append(LineAction(line.line_id, "decline", 0, ["R4"]))
        elif reading.used:
            actions.append(LineAction(line.line_id, "decline", 0, ["R1", "R2"]))
        elif days <= window:
            if reading.wants_exchange:
                actions.append(LineAction(line.line_id, "exchange", 0, ["R1"]))
            elif order.gift:
                actions.append(LineAction(line.line_id, "credit", value, ["R8", "R5"] + value_rules))
            else:
                actions.append(LineAction(line.line_id, "refund", value, ["R1", "R5"] + value_rules))
        elif days <= policy.late_until_day:
            kind = "exchange" if reading.wants_exchange else "offer_credit"
            rules = ["R2"] + (["R8"] if order.gift else []) + (["R5"] if kind != "exchange" else [])
            actions.append(LineAction(line.line_id, kind, value, rules + value_rules))
        else:
            actions.append(LineAction(line.line_id, "decline", 0, ["R2"]))

    return _combine(order, reading, actions, policy, days)


def _combine(
    order: Order, reading: Reading, actions: list[LineAction], policy: Policy, days: int
) -> Decision:
    """One decision per ticket. The label fee is taken once per return (R5)."""
    kinds = {a.kind for a in actions}
    if not kinds:  # nothing on the order to return: a person looks at it
        return Decision("handoff", ["R11"], reason="no returnable lines on the order", days=days)
    rules = _rules(*[r for a in actions for r in a.rules])
    if kinds == {"decline"}:
        return Decision("decline", rules, actions=actions, days=days)
    if "replace" in kinds:
        # Replacement first; fallback refund (shop error: item + original shipping, no fee).
        fallback = sum(a.amount for a in actions if a.kind == "replace") + order.shipping_fee
        return Decision("replace", rules, amount=fallback, actions=actions, days=days,
                        needs_approval=fallback > policy.approval_limit)
    if kinds <= {"exchange", "decline"}:
        return Decision("exchange", rules, actions=actions, days=days)

    money = [a for a in actions if a.kind in ("refund", "credit", "offer_credit")]
    kind = money[0].kind
    total = sum(a.amount for a in money)
    if reading.shop_error:
        total += order.shipping_fee  # R5: free label and shipping refunded
    else:
        total = max(0, total - policy.label_fee)  # R5: $8 once per return
    if kind == "offer_credit" and policy.late_credit_bonus_pct:
        total = total + (total * policy.late_credit_bonus_pct + 50) // 100
    # The fee and shipping sit on the first money line; per-line amounts stay within R6.
    _spread(money, total)
    needs_approval = kind in ("refund", "credit") and total > policy.approval_limit
    if needs_approval:
        rules = _rules(*rules, "R10")
    return Decision(kind, rules, amount=total, actions=actions, needs_approval=needs_approval,
                    days=days)


def _spread(money: list[LineAction], total: int) -> None:
    """Set each money line's amount so they sum to total, taking the difference on the first."""
    if not money:
        return
    rest = sum(a.amount for a in money[1:])
    money[0].amount = total - rest
    if money[0].amount < 0:  # fee larger than the first line: take it from later lines
        carry = -money[0].amount
        money[0].amount = 0
        for a in money[1:]:
            take = min(carry, a.amount)
            a.amount -= take
            carry -= take


def money(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"
