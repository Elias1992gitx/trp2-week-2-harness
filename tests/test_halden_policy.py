"""The brief's ten Halden Trail examples (E1-E10) and the change order, as checks.

Run: uv run pytest
"""

import datetime as dt

from harness.apps.halden.policy import (
    POLICY_V1,
    POLICY_V2,
    KitPart,
    Line,
    Order,
    Reading,
    decide,
)

NOW = "2026-12-14T15:00:00Z"  # Dec 14, 10:00 Eastern


def order(price, delivered, **kw):
    lines = kw.pop("lines", None) or [Line("L1", "item", price, final_sale=kw.pop("final_sale", False))]
    return Order("HT-1", "a@example.com", dt.date.fromisoformat(delivered), lines, **kw)


def test_e1_refund_less_label():
    d = decide(order(18000, "2026-12-01"), Reading(), NOW)
    assert (d.kind, d.amount, d.needs_approval, d.rules) == ("refund", 17200, False, ["R1", "R5"])


def test_e2_above_limit_needs_approval():
    d = decide(order(42000, "2026-11-28"), Reading(), NOW)
    assert (d.kind, d.amount, d.needs_approval) == ("refund", 41200, True)
    assert d.rules == ["R1", "R5", "R10"]
    assert d.days == 16


def test_e3_late_return_offers_credit():
    d = decide(order(16000, "2026-10-20"), Reading(), NOW)
    assert (d.kind, d.amount, d.needs_approval, d.rules) == ("offer_credit", 15200, False, ["R2", "R5"])


def test_e4_defect_replacement_first_then_full_refund_with_shipping():
    o = order(4500, "2026-12-10", shipping_fee=695)
    d = decide(o, Reading(damaged_on_arrival=True), "2026-12-11T15:00:00Z")
    assert (d.kind, d.amount) == ("replace", 5195)
    assert d.rules == ["R3", "R5"]
    d = decide(o, Reading(damaged_on_arrival=True, declines_replacement=True), "2026-12-11T15:00:00Z")
    assert (d.kind, d.amount) == ("refund", 5195)


def test_e5_final_sale_declined():
    d = decide(order(2000, "2026-12-09", final_sale=True), Reading(), NOW)
    assert (d.kind, d.rules) == ("decline", ["R4"])


def test_e6_unidentified_asks():
    d = decide(None, Reading(), NOW)
    assert (d.kind, d.rules) == ("ask", ["R9"])


def test_e7_gift_gets_credit():
    d = decide(order(9000, "2026-12-04", gift=True), Reading(), NOW)
    assert (d.kind, d.amount, d.rules) == ("credit", 8200, ["R5", "R8"])


def test_e8_injury_hands_off():
    d = decide(order(11000, "2026-11-24"), Reading(injury=True, defect=True), NOW)
    assert (d.kind, d.rules) == ("handoff", ["R11"])


def test_e9_kit_part():
    kit = Line("L1", "cook kit", 12000, kit_parts=[KitPart("pot", 8000), KitPart("pan", 6000)])
    o = order(0, "2026-12-02", lines=[kit])
    d = decide(o, Reading(kit_parts={"L1": ["pan"]}), NOW)
    assert (d.kind, d.amount) == ("refund", 4343)
    assert d.rules == ["R1", "R5", "R12"]


def test_e10_many_returns_hands_off():
    d = decide(order(3500, "2026-12-06"), Reading(), NOW, returns_last_90d=4)
    assert (d.kind, d.rules) == ("handoff", ["R11"])
    assert decide(order(3500, "2026-12-06"), Reading(), NOW, returns_last_90d=3).kind == "refund"


def test_window_edges_day_30_in_day_31_out():
    assert decide(order(5000, "2026-11-14"), Reading(), NOW).kind == "refund"  # day 30
    assert decide(order(5000, "2026-11-13"), Reading(), NOW).kind == "offer_credit"  # day 31
    assert decide(order(5000, "2026-10-15"), Reading(), NOW).kind == "offer_credit"  # day 60
    assert decide(order(5000, "2026-10-14"), Reading(), NOW).kind == "decline"  # day 61


def test_limit_250_exactly_needs_no_approval():
    assert not decide(order(25800, "2026-12-01"), Reading(), NOW).needs_approval  # 250.00
    assert decide(order(25801, "2026-12-01"), Reading(), NOW).needs_approval


def test_incomplete_return_and_cap():
    d = decide(order(10000, "2026-12-01"), Reading(incomplete=True), NOW)
    assert (d.amount, d.rules) == (7700, ["R1", "R5", "R7"])  # 100 - 15% - 8
    o = order(10000, "2026-12-01")
    o.lines[0].refunded = 9000
    assert decide(o, Reading(), NOW).amount == 200  # min(100, 100-90) - 8


def test_used_item_declined():
    assert decide(order(5000, "2026-12-01"), Reading(used=True), NOW).kind == "decline"


def test_eastern_date_counts_late_utc_as_previous_day():
    # 03:00 UTC on Dec 15 is still Dec 14 in Denver/New York: day 30, not 31.
    assert decide(order(5000, "2026-11-14"), Reading(), "2026-12-15T03:00:00Z").kind == "refund"


def test_change_e1_needs_approval_under_v2():
    d = decide(order(18000, "2026-12-01"), Reading(), NOW, policy=POLICY_V2)
    assert (d.amount, d.needs_approval) == (17200, True)


def test_change_e3_credit_bonus():
    d = decide(order(16000, "2026-10-20"), Reading(), NOW, policy=POLICY_V2)
    assert (d.kind, d.amount) == ("offer_credit", 16720)


def test_change_holiday_window_45_days():
    # Delivered Nov 15 (holiday range), day 44 -> full refund under v2, credit under v1.
    o = order(5000, "2026-11-15")
    when = "2026-12-29T15:00:00Z"
    assert decide(o, Reading(), when, policy=POLICY_V1).kind == "offer_credit"
    assert decide(o, Reading(), when, policy=POLICY_V2).kind == "refund"
    # Delivered Nov 14 (outside the range) keeps 30 days.
    assert decide(order(5000, "2026-11-14"), Reading(), "2026-12-16T15:00:00Z", policy=POLICY_V2).kind == "offer_credit"


def test_policy_v1_unchanged_defaults():
    assert POLICY_V1.approval_limit == 25000 and POLICY_V1.late_credit_bonus_pct == 0
