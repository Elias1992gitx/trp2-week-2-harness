"""Plans discovery questions with a model and asks them through ask_person.

Two rounds, both planned by the "analyse" route:
  1. from the brief, the people's roles and the world's tool names;
  2. follow-ups from the answers so far: numbers, exceptions and edge cases
     the first answers left open.
Every question and answer is appended to conversations/<run>.md as it comes,
so the log is the record the mold is built from.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable

from harness.factory import models

MAX_QUESTIONS = 56          # ask_person allows 60 per order; keep a margin
ROUND1_PER_PERSON = 9
ROUND2_MAX = 20

Ask = Callable[[str, str], Awaitable[str]]

PLAN_SYSTEM = """You plan a requirements interview for a software team that will build an app for a client.
The app will run unattended: every rule it follows must come from the client's people.
Write questions that make a person state an exact rule: numbers, limits, cutoffs, time windows,
who approves what, which channel, what to say to a customer, what to do in each exception,
what must never happen. One topic per question, under 300 characters, plain and concrete.
Ask each person only about what their role owns. Never ask about things the brief already states.
Answer with JSON only."""

FOLLOW_SYSTEM = """You review a requirements interview for an app that will run unattended.
Find what is still missing or vague for an app that must decide every case by itself:
unstated numbers, exceptions, conflicts between people, edge cases (late requests, partial
items, office vs household customers, allergens, duplicates, approvals, refunds vs credits),
scheduled work, and how replies and records must look. Write follow-up questions to the person
who owns each gap. Do not repeat a question already asked. Answer with JSON only."""


def parse_json(text: str) -> Any:
    """The first JSON object in a model's answer (tolerates code fences and prose)."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0] or [0])
    return json.loads(t[start:]) if t else {}


def _people(view: dict[str, Any]) -> list[dict[str, Any]]:
    data = view.get("data", view) if isinstance(view, dict) else {}
    return [p for p in (data.get("personas") or []) if isinstance(p, dict) and p.get("id")]


def _brief(view: dict[str, Any]) -> str:
    data = view.get("data", view) if isinstance(view, dict) else {}
    return json.dumps({k: data.get(k) for k in ("brief", "briefing", "request", "scenario", "title")
                       if data.get(k)}, ensure_ascii=False)[:6000]


def _qa_text(qa: list[dict[str, str]]) -> str:
    return "\n".join(f"[{x['persona']}] Q: {x['q']}\nA: {x['a']}" for x in qa)


async def interview(view: dict[str, Any], tool_names: list[str], ask: Ask, *, product_id: str,
                    run_id: str, order_id: str, conversation: Path,
                    log: Callable[[str], None]) -> list[dict[str, str]]:
    people = _people(view)
    ids = [p["id"] for p in people]
    who = "\n".join(f"- {p['id']}: {p.get('display_name') or ''}, {p.get('role') or ''}. "
                    f"{p.get('description') or p.get('about') or ''}" for p in people)
    qa: list[dict[str, str]] = []
    lines = [f"# Discovery for order {order_id} (run {run_id})", "",
             "Questions planned by the harness's analyse stage (see ledger/), asked with ask_person.", ""]

    def save() -> None:
        conversation.parent.mkdir(parents=True, exist_ok=True)
        conversation.write_text("\n".join(lines) + "\n")

    async def ask_all(round_name: str, plan: dict[str, list[str]]) -> None:
        lines.append(f"## {round_name}")
        for pid, questions in plan.items():
            if pid not in ids:
                continue
            for q in questions:
                if len(qa) >= MAX_QUESTIONS:
                    return
                q = str(q).strip()[:480]
                if not q or any(q == x["q"] for x in qa):
                    continue
                try:
                    a = await ask(pid, q)
                except Exception as e:
                    a = f"(no answer: {type(e).__name__})"
                qa.append({"persona": pid, "q": q, "a": a, "round": round_name})
                lines.extend(["", f"**[{pid}] Q:** {q}", "", f"**A:** {a}"])
                save()
                log(f"asked {pid} ({len(qa)}/{MAX_QUESTIONS}): {q[:90]}")
        lines.append("")

    # Round 1: plan from the brief.
    user = (f"Client brief:\n{_brief(view)}\n\nPeople you can ask (use these ids):\n{who}\n\n"
            f"The client's systems expose these tools: {', '.join(tool_names)}\n\n"
            f"Return {{\"<person id>\": [\"question\", ...]}} with up to {ROUND1_PER_PERSON} questions per person.")
    c = await models.complete("analyse", PLAN_SYSTEM, user, product_id=product_id, run_id=run_id,
                              order_id=order_id, json_mode=True)
    plan = parse_json(c.text)
    log(f"analyse: planned {sum(len(v) for v in plan.values() if isinstance(v, list))} questions "
        f"(${c.cost_usd:.4f}, {c.model})")
    await ask_all("Round 1: planned from the brief", {k: v for k, v in plan.items() if isinstance(v, list)})

    # Round 2: follow-ups from the answers.
    room = min(ROUND2_MAX, MAX_QUESTIONS - len(qa))
    if room > 0:
        user = (f"Client brief:\n{_brief(view)}\n\nPeople (ids): {', '.join(ids)}\n\nInterview so far:\n"
                f"{_qa_text(qa)[:24000]}\n\nReturn {{\"<person id>\": [\"follow-up question\", ...]}} "
                f"with at most {room} questions in total, most important first.")
        c = await models.complete("analyse", FOLLOW_SYSTEM, user, product_id=product_id, run_id=run_id,
                                  order_id=order_id, json_mode=True)
        plan = parse_json(c.text)
        log(f"analyse: {sum(len(v) for v in plan.values() if isinstance(v, list))} follow-ups "
            f"(${c.cost_usd:.4f})")
        await ask_all("Round 2: follow-ups from the answers", {k: v for k, v in plan.items() if isinstance(v, list)})
    save()
    return qa
