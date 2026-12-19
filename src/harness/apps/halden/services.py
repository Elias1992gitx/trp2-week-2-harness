"""The Halden Trail services through the world's MCP tools.

Tool names and argument names differ between service versions, so each
operation lists the names it accepts, and arguments are filtered to what the
discovered schema takes. Every changing call carries an idempotency key.
Retries cover the help desk's 503s and short outages.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

import anyio

from harness.apps.halden.policy import KitPart, Line, Order
from harness.world import client as world_client

OPS: dict[str, list[str]] = {
    "get_ticket": ["helpdesk_get_ticket"],
    "reply": ["helpdesk_reply"],
    "note": ["helpdesk_note", "helpdesk_add_note", "helpdesk_internal_note"],
    "set_status": ["helpdesk_set_status"],
    "customer_returns": ["helpdesk_customer_returns"],
    "get_order": ["payments_get_order", "payments_get"],
    "find_orders": ["payments_find_orders", "helpdesk_search"],
    "refund": ["payments_refund"],
    "credit": ["payments_credit", "payments_issue_credit"],
    "exchange": ["payments_exchange"],
    "replacement": ["payments_replacement", "payments_replace"],
    "label": ["payments_label", "payments_create_label"],
    "request_approval": ["teamchat_request_approval"],
    "get_approval": ["teamchat_get_approval"],
}

RETRY_FOR_S = 90  # the channel answers "deferred" by 45 s, so work may keep retrying after that (run 4 outage)


class ServiceError(RuntimeError):
    def __init__(self, tool: str, code: str, message: str = "") -> None:
        super().__init__(f"{tool}: {code} {message[:200]}")
        self.tool = tool
        self.code = code


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def load_schemas(run_id: str | None) -> dict[str, dict[str, Any]]:
    """The tool schemas discovery saved for this run (name -> input schema)."""
    if not run_id:
        return {}
    import re

    path = Path("docs/world-tools") / (re.sub(r"[^A-Za-z0-9_.-]", "_", run_id)[:80] + ".json")
    if not path.exists():
        return {}
    return {t["name"]: t.get("input_schema") or {} for t in json.loads(path.read_text())}


class Services:
    def __init__(self, mcp_url: str, token: str, schemas: dict[str, dict[str, Any]]) -> None:
        self.mcp_url = mcp_url
        self.token = token
        self.schemas = schemas

    def tool_for(self, op: str) -> str | None:
        if op not in OPS:  # a plain tool name (generated apps call tools by name)
            return op if not self.schemas or op in self.schemas else None
        for name in OPS[op]:
            if not self.schemas or name in self.schemas:
                return name
        return None

    def has(self, op: str) -> bool:
        return self.tool_for(op) is not None

    def takes(self, op: str, arg: str) -> bool:
        tool = self.tool_for(op)
        props = (self.schemas.get(tool or "") or {}).get("properties")
        return props is None or arg in props

    def _args(self, tool: str, candidates: dict[str, Any]) -> dict[str, Any]:
        props = (self.schemas.get(tool) or {}).get("properties")
        args = {k: v for k, v in candidates.items() if v is not None}
        if props is not None:
            args = {k: v for k, v in args.items() if k in props}
        return args

    async def call(self, op: str, **candidates: Any) -> Any:
        tool = self.tool_for(op)
        if tool is None:
            raise ServiceError(op, "no_tool", "no such tool in this world")
        args = self._args(tool, candidates)
        deadline = time.monotonic() + RETRY_FOR_S
        delay = 1.0
        while True:
            try:
                return await self._call_once(tool, args)
            except ServiceError as e:
                if not _retryable(e.code) or time.monotonic() + delay > deadline:
                    raise
                _log(f"{tool}: {e.code}; retrying in {delay:.0f}s")
            except Exception as e:  # network or protocol: retry, same idempotency key
                if time.monotonic() + delay > deadline:
                    raise ServiceError(tool, "unreachable", type(e).__name__) from e
                _log(f"{tool}: {type(e).__name__}; retrying in {delay:.0f}s")
            await anyio.sleep(delay)
            delay = min(delay * 2, 10)

    async def _call_once(self, tool: str, args: dict[str, Any]) -> Any:
        async with world_client.connect(self.mcp_url, self.token) as session:
            result = await session.call_tool(tool, args)
        data = result.structured_content
        if data is None:
            for c in result.content:
                if getattr(c, "text", None):
                    try:
                        data = json.loads(c.text)
                    except json.JSONDecodeError:
                        data = {"text": c.text}
                    break
        if isinstance(data, dict) and data.get("ok") is False or result.is_error:
            err = data.get("error") if isinstance(data, dict) else None
            code = (err.get("code") if isinstance(err, dict) else err) or "error"
            msg = (err.get("message") if isinstance(err, dict) else "") or ""
            if result.is_error and not isinstance(data, dict):
                msg = " ".join(c.text for c in result.content if getattr(c, "text", None))
            raise ServiceError(tool, str(code), str(msg))
        if isinstance(data, dict) and "data" in data and data.get("ok") is True:
            data = data["data"]
        if isinstance(data, dict) and "status" in data and "response" in data:
            response = data.get("response")
            if data.get("status") == "error":
                err = response.get("error") if isinstance(response, dict) else response
                code = (err.get("code") if isinstance(err, dict) else err) or "error"
                msg = (err.get("message") if isinstance(err, dict) else "") or ""
                raise ServiceError(tool, str(code), str(msg))
            return response
        return data


def _retryable(code: str) -> bool:
    c = code.lower()
    return any(k in c for k in ("503", "unavailable", "timeout", "busy", "outage", "rate", "unreachable", "brownout", "temporar"))


# ---- normalising what the services return -------------------------------------


def _pick(d: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def cents(value: Any, minor: bool = True) -> int:
    if value is None:
        return 0
    if isinstance(value, dict):
        value = _pick(value, "amount", "minor", "value", default=0)
    if isinstance(value, float) or (isinstance(value, str) and "." in value):
        return int(round(float(value) * 100))
    return int(value) if minor else int(value) * 100


def _date(value: Any) -> dt.date | None:
    if not value:
        return None
    from harness.apps.halden.policy import eastern_date

    try:
        return eastern_date(str(value))
    except ValueError:
        return None


def to_order(data: Any) -> Order | None:
    if not isinstance(data, dict):
        return None
    d = data.get("order") if isinstance(data.get("order"), dict) else data
    lines = []
    shipping_fee, shipping_line = 0, None
    raw_lines = _pick(d, "lines", "items", "line_items", default=[]) or []
    if isinstance(raw_lines, dict):  # keyed by line id
        raw_lines = [dict(v, line_id=v.get("line_id") or k) if isinstance(v, dict) else v
                     for k, v in raw_lines.items()]
    for i, raw in enumerate(raw_lines):
        if not isinstance(raw, dict):
            continue
        lid = str(_pick(raw, "line_id", "id", "sku", default=f"line-{i}"))
        if lid.upper() == "SHIP" or str(raw.get("sku") or "").upper() == "SHIP":
            shipping_line = lid
            shipping_fee = _remaining(raw)
            continue
        parts_raw = _pick(raw, "kit_parts", "parts", "kit", default=[]) or []
        if isinstance(parts_raw, dict):
            parts_raw = [dict(v, name=v.get("name") or k) for k, v in parts_raw.items() if isinstance(v, dict)]
        parts = [
            KitPart(str(_pick(p, "name", "part", "title", "sku", default="")).lower(),
                    cents(_pick(p, "list_price", "list_price_minor", "price", default=0)))
            for p in parts_raw
            if isinstance(p, dict)
        ]
        lines.append(
            Line(
                line_id=str(_pick(raw, "line_id", "id", "sku", default=f"line-{i}")),
                name=str(_pick(raw, "name", "title", "product", "description", "sku", default="")),
                price_paid=cents(_pick(raw, "price_paid", "paid", "amount_paid", "price", "amount")),
                refunded=cents(_pick(raw, "price_paid", "paid", "amount_paid", "price", "amount")) - _remaining(raw),
                final_sale=bool(_pick(raw, "final_sale", "is_final_sale", default=False)),
                kit_parts=parts,
            )
        )
    customer = d.get("customer") if isinstance(d.get("customer"), dict) else {}
    customer_id = d.get("customer") if isinstance(d.get("customer"), str) else (
        customer.get("id") or customer.get("customer_id") or d.get("customer_id"))
    return Order(
        order_id=str(_pick(d, "order_id", "id", default="")),
        email=_pick(d, "customer_email", "email", default=None) or customer.get("email"),
        delivered=_date(_pick(d, "delivered_at", "delivery_date", "delivered", "delivered_on")),
        lines=lines,
        gift=bool(_pick(d, "gift", "is_gift", default=False)),
        shipping_fee=shipping_fee or cents(_pick(d, "shipping_fee", "shipping", "shipping_paid")),
        open_dispute=bool(_pick(d, "dispute_open", "open_dispute", "has_open_dispute", "dispute", default=False)),
        customer_id=str(customer_id) if customer_id else None,
        shipping_line_id=shipping_line,
    )


def _remaining(raw: dict[str, Any]) -> int:
    """What is still refundable on a line: remaining if given, else paid - refunded - credited (R6)."""
    if raw.get("remaining") is not None:
        return cents(raw["remaining"])
    paid = cents(_pick(raw, "price_paid", "paid", "amount_paid", "price", "amount"))
    done = cents(_pick(raw, "refunded", "amount_refunded", "already_refunded", "refunded_amount"))
    return max(0, paid - done - cents(raw.get("credited")))


def to_ticket(data: Any) -> dict[str, Any]:
    d = data.get("ticket") if isinstance(data, dict) and isinstance(data.get("ticket"), dict) else (data or {})
    customer = d.get("customer") if isinstance(d.get("customer"), dict) else {}
    if isinstance(d.get("customer"), str):
        customer = {"id": d["customer"]}
    return {
        "ticket_id": str(_pick(d, "ticket_id", "id", default="")),
        "order_id": str(_pick(d, "order_id", "order", default="") or ""),
        "email": _pick(d, "email", "customer_email", "from", default=None) or customer.get("email"),
        "customer_id": _pick(d, "customer_id", default=None) or customer.get("id") or customer.get("customer_id"),
        "name": customer.get("name") or _pick(d, "customer_name", "name", default=None),
        "text": str(_pick(d, "text", "body", "message", "description", "content", default="")),
        "subject": str(_pick(d, "subject", "title", default="")),
        "status": _pick(d, "status", default=None),
        "merged_into": _pick(d, "merged_into", "merged_into_ticket_id", default=None),
    }


def count_returns(data: Any) -> int:
    if isinstance(data, int):
        return data
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        n = _pick(data, "count", "returns_count", "total", default=None)
        if isinstance(n, int):
            return n
        for k in ("returns", "items", "tickets"):
            if isinstance(data.get(k), list):
                return len(data[k])
    return 0


def order_ids(data: Any) -> list[str]:
    if isinstance(data, dict):
        for k in ("orders", "order_ids", "ids", "results", "items"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    out = []
    for o in data if isinstance(data, list) else []:
        oid = o if isinstance(o, str) else (o.get("order_id") or o.get("id") if isinstance(o, dict) else None)
        if oid:
            out.append(str(oid))
    return out
