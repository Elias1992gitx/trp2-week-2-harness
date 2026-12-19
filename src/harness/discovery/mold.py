"""Turns the logged interview into a mold: the versioned source a product is built from.

Every rule carries its source (persona and the question it answered). A rule
nobody stated is a default: marked "default": true with the reason it was
chosen, so a client can confirm or change it. The mold is written as
molds/<product>/<version>.json and .md, and is what the builder and the
examiner both read; only the examiner's checks are kept from the builder.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from harness.discovery.interviewer import parse_json
from harness.factory import models

MOLD_SYSTEM = """You write the mold for an app: the exact specification it will be built from.
Use only what the client's people said in the interview and what the brief states. Where a case
the app must handle has no stated rule, choose a safe default (prefer handing to a person,
asking the customer, or taking no money action) and mark it "default": true with the reason.
Never invent numbers without marking them as defaults. Quote the source of every stated rule.
Answer with one JSON object only, in exactly this shape:
{
 "product": str, "purpose": str, "timezone": str,
 "request_kinds": [{"kind": str, "what": str}],
 "rules": [{"id": "R1", "title": str, "rule": str,
            "params": {<name>: <number|string|bool>},
            "applies_to": [<request kind or topic>],
            "source": {"persona": str, "quote": str} | null,
            "default": bool, "reason": str}],
 "approvals": {"limit": number|null, "currency": str, "channel": str, "who": str, "source": str},
 "replies": {"style": str, "signature": str, "must_name_rule": bool},
 "statuses": {"solved": str, "waiting": str, "person": str},
 "handoff_to_person": [str],
 "scheduled_jobs": [{"kind": str, "what": str, "output": str, "where": str}],
 "services": [{"tool": str, "use": str}],
 "never": [str],
 "success": str,
 "open_questions": [str]
}"""


def write(product_id: str, version: str, mold: dict[str, Any]) -> Path:
    d = Path("molds") / product_id
    d.mkdir(parents=True, exist_ok=True)
    mold = {**mold, "product_id": product_id, "version": version}
    (d / f"{version}.json").write_text(json.dumps(mold, indent=2, ensure_ascii=False))
    (d / f"{version}.md").write_text(render(mold))
    return d / f"{version}.json"


def load(product_id: str, version: str) -> dict[str, Any]:
    return json.loads((Path("molds") / product_id / f"{version}.json").read_text())


def render(m: dict[str, Any]) -> str:
    out = [f"# Mold: {m.get('product')} {m.get('version')}", "", m.get("purpose", ""), "",
           f"Time zone: {m.get('timezone')}", "", "## Rules", ""]
    for r in m.get("rules", []):
        src = r.get("source") or {}
        tag = "**DEFAULT**" if r.get("default") else f"from {src.get('persona')}: \"{src.get('quote', '')[:160]}\""
        out.append(f"- **{r.get('id')} {r.get('title')}**: {r.get('rule')} "
                   f"{json.dumps(r.get('params') or {})}. {tag}. Reason: {r.get('reason', '')}")
    for key in ("approvals", "replies", "statuses"):
        out += ["", f"## {key.title()}", "", "```json", json.dumps(m.get(key), indent=2, ensure_ascii=False), "```"]
    for key in ("request_kinds", "handoff_to_person", "scheduled_jobs", "services", "never", "open_questions"):
        out += ["", f"## {key.replace('_', ' ').title()}", ""]
        out += [f"- {json.dumps(x, ensure_ascii=False) if isinstance(x, dict) else x}" for x in m.get(key) or []]
    out += ["", f"Success: {m.get('success')}", ""]
    return "\n".join(out)


async def from_interview(brief: str, qa: list[dict[str, str]], tools: list[dict[str, Any]], *,
                         product_id: str, run_id: str, order_id: str, version: str,
                         change_text: str | None = None, base: dict[str, Any] | None = None,
                         known: str = "") -> dict[str, Any]:
    tool_lines = "\n".join(f"- {t.get('name')}: {(t.get('description') or '')[:160]} "
                           f"args={list(((t.get('input_schema') or t.get('inputSchema') or {}).get('properties') or {}))}"
                           for t in tools)
    interview = "\n".join(f"[{x['persona']}] Q: {x['q']}\nA: {x['a']}" for x in qa)
    user = (f"Brief:\n{brief}\n\nWritten policies and data read from the client's systems "
            f"(cite as source persona \"policy:<tool name>\"):\n{known[:20000] or '(none)'}\n\n"
            f"Interview:\n{interview}\n\nTools:\n{tool_lines}")
    if change_text and base:
        user = (f"The current mold:\n{json.dumps(base, ensure_ascii=False)}\n\nA change order from the client:\n"
                f"{change_text}\n\nApply the change: update only what it changes, keep every other rule, "
                f"add a rule source of the change order for what changed.\n\n" + user)
    c = await models.complete("mold", MOLD_SYSTEM, user[:60000], product_id=product_id, run_id=run_id,
                              order_id=order_id, version=version, json_mode=True)
    return parse_json(c.text)
