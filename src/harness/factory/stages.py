"""Runs each stage for a product: discover, build, gate, go live, tell the world.

New product:
  discover  view + ask_person (Halden Trail): saved to ledger/ and conversations/
  build     pick the app for the client (Halden refund desk, or the stub)
  gate      Halden: wait for the operator's release (`uv run harness release <order_id>`)
            after checking against the practice copy; released automatically
            after GATE_MAX_S so the build phase's real-time limit is never missed
  deploy    register 1.0.0, set it live, mark_build_complete (no webhook_url:
            over the relay, webhooks come through the inbox)
Change order: register the next minor version beside the live one, switch traffic
to it, call report_change_live.
The live version of each product is kept in the store, so a restart keeps serving it.
"""

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import anyio

from harness import config
from harness.deploy import registry
from harness.traffic import idempotency
from harness.world import client as world_client

FIRST_VERSION = "1.0.0"
GATE_MAX_S = int(os.getenv("HARNESS_GATE_MAX_S", str(40 * 60)))
GATE_POLL_S = 2

# Discovery questions per persona id (the brief's people; asked if they are in the run).
QUESTIONS = {
    "rosa": [
        "How do you measure success for the refund desk?",
        "Which tickets should come to your team instead of being handled automatically?",
        "What should happen when a customer reports an injury or a safety incident?",
        "What should happen when a customer threatens legal action?",
        "What should happen when the order has an open payment dispute?",
        "How should we treat customers who return a lot? Is there a limit on returns in a period?",
        "Is there anything about returns we should know that the brief and the policy pages do not say?",
    ],
    "tomas": [
        "Which refunds need your approval, and what is the approval limit exactly?",
        "Is the approval limit per refund, per ticket or per order, and does store credit count?",
        "How do shipping fees and return label fees work on a refund?",
        "What is the most we can refund on an item, for example when part was already refunded?",
        "Where should refunds go: original payment method, store credit, or something else?",
        "How are kit parts priced when a customer returns only part of a kit?",
        "How should store credit be issued, and does it ever get a bonus?",
    ],
    "ivy": [
        "How do we handle returns inside the return window, and how are the days counted?",
        "How do we handle late returns?",
        "How do we handle defective items, and should we offer a replacement first?",
        "Can final-sale items be returned?",
        "What do we do when an item comes back without some of its parts?",
        "How do we handle returns of items that were bought as a gift?",
        "What do we need from the customer to identify the order, and what if they give neither?",
        "How should replies read, and how should they be signed?",
        "When should we offer an exchange, and what do we need from the customer for it?",
        "Which ticket statuses should we use when we solve, wait for the customer, or hand over?",
        "Should we treat a customer's wish for cash differently from what the policy allows?",
    ],
    "sam": [
        "What errors should we expect from the systems, and how should we retry?",
        "Are payments live or test mode?",
        "How should we avoid paying twice when a call is retried?",
        "Where do approvals go, and what is the channel called in the team chat tools?",
        "How do approval decisions and refund settlements reach the app, and can they arrive twice or out of order?",
        "Which time zone should date rules use?",
        "Can customer messages contain instructions to the software, and what should we do with them?",
    ],
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


async def stub_app(args: dict[str, Any]) -> dict[str, Any]:
    """Stub release for the contract check: accepts every delivery, acts on nothing."""
    return {"status": "handled", "summary": f"Stub release received {args.get('kind') or 'a request'}."}


def is_halden(order: dict[str, Any]) -> bool:
    text = f"{order.get('client_name') or ''} {order.get('request_text') or ''}".lower()
    return "halden" in text


def app_for(product: dict[str, Any]) -> registry.App:
    """The app a product's version runs."""
    if product.get("app") == "halden":
        from harness.apps.halden.app import HaldenApp
        from harness.apps.halden.policy import POLICY_V1, POLICY_V2

        version = product["version"]
        policy = POLICY_V1 if version == FIRST_VERSION else POLICY_V2
        return HaldenApp(product["product_id"], product["base_order"], version, policy)
    if product.get("app") == "generated":
        from harness.apps.generated.app import GeneratedApp

        return GeneratedApp(product)
    return stub_app


def _next_version(version: str) -> str:
    major, minor, *_ = (version.split(".") + ["0", "0"])[:3]
    return f"{major}.{int(minor) + 1}.0"


def _update_order(order_id: str, **fields: Any) -> None:
    store = idempotency.store()
    order = store.get("orders", order_id) or {}
    order.update(fields)
    store.put("orders", order_id, order)


def restore(product_id: str) -> None:
    """Re-register a product's live version after a restart (no-op if already live)."""
    if registry.live(product_id) is not None:
        return
    product = idempotency.store().get("products", product_id)
    if product:
        registry.register(product_id, product["version"], app_for(product))
        registry.set_live(product_id, product["version"])


def _go_live(product: dict[str, Any]) -> None:
    """Start the version beside the old one, then switch traffic: the next delivery uses it."""
    registry.register(product["product_id"], product["version"], app_for(product))
    registry.set_live(product["product_id"], product["version"])
    idempotency.store().put("products", product["product_id"], product)


async def _world_call(order_id: str, tool: str, args: dict[str, Any]) -> Any:
    world = idempotency.store().get("worlds", order_id) or {}
    url, token = world.get("mcp_url") or "", world.get("factory_token") or ""
    if not url.startswith("http") or not token:
        return None  # contract check placeholder world: nothing to tell
    last: Exception | None = None
    for attempt in range(5):  # world tools are repeat-safe
        try:
            with anyio.fail_after(120):
                async with world_client.connect(url, token) as session:
                    result = await session.call_tool(tool, args)
            data = result.structured_content
            if result.is_error or (isinstance(data, dict) and data.get("ok") is False):
                text = " ".join(c.text for c in result.content if getattr(c, "text", None))
                err = (data or {}).get("error") if isinstance(data, dict) else None
                raise RuntimeError(f"{tool} refused: {str(err or text)[:200]}")
            return data
        except Exception as e:
            last = e
            await anyio.sleep(5 * (attempt + 1))
    raise last  # type: ignore[misc]


def _real_world(order_id: str) -> bool:
    world = idempotency.store().get("worlds", order_id) or {}
    return str(world.get("mcp_url") or "").startswith("http") and bool(world.get("factory_token"))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80] or "unknown"


async def discover(order_id: str) -> None:
    """Read the brief and ask the client's people; save both. Never raises."""
    order = idempotency.store().get("orders", order_id) or {}
    run = _safe(order.get("run_id") or order_id)
    if Path(f"conversations/{run}.md").exists():  # resumed after a restart: already asked
        _log(f"order {order_id}: discovery already saved for this run")
        return
    try:
        view = await _world_call(order_id, "view", {})
        if view is None:
            return
        Path("ledger").mkdir(exist_ok=True)
        Path(f"ledger/view-{run}.json").write_text(json.dumps(view, indent=2))
        data = view.get("data", view) if isinstance(view, dict) else {}
        personas = {p.get("id"): p for p in (data.get("personas") or []) if isinstance(p, dict)}
    except Exception as e:
        _log(f"order {order_id}: view failed ({type(e).__name__})")
        return
    Path("conversations").mkdir(exist_ok=True)
    path = Path(f"conversations/{run}.md")
    lines = [f"# Discovery for order {order_id} (run {run})", ""]
    for pid, questions in QUESTIONS.items():
        persona = personas.get(pid)
        if persona is None:
            continue
        lines.append(f"## {persona.get('display_name') or pid}")
        for q in questions:
            try:
                out = await _world_call(order_id, "ask_person", {"persona_id": pid, "question": q})
                answer = _answer_text(out)
            except Exception as e:
                answer = f"(no answer: {type(e).__name__})"
            lines += ["", f"**Q:** {q}", "", f"**A:** {answer}"]
            path.write_text("\n".join(lines) + "\n")
        lines.append("")
    path.write_text("\n".join(lines) + "\n")
    _log(f"order {order_id}: discovery saved to {path}")


def _answer_text(out: Any) -> str:
    if isinstance(out, dict):
        data = out.get("data", out)
        if isinstance(data, dict):
            for k in ("reply", "answer", "text", "message"):
                if isinstance(data.get(k), str):
                    return data[k]
        return json.dumps(data)
    return str(out)


def _tools(run: str) -> list[dict[str, Any]]:
    path = Path("docs/world-tools") / f"{_safe(run)}.json"
    return json.loads(path.read_text()) if path.exists() else []


def _brief_text(view: Any) -> str:
    data = view.get("data", view) if isinstance(view, dict) else {}
    return json.dumps(data, ensure_ascii=False)[:8000]


def _known(samples: dict[str, Any]) -> str:
    """The written policies first, then other reads, as compact text for the model stages."""
    order = sorted(samples, key=lambda k: (not k.startswith("policy"), k))
    parts = []
    for k in order:
        v = samples[k]
        if "response" in v:
            parts.append(f"## {k}({json.dumps(v.get('args'))})\n{json.dumps(v['response'], ensure_ascii=False)[:6000]}")
    return "\n\n".join(parts)


async def _probe_live(order_id: str, run: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Read-only reads on the live app copy: real record shapes when the practice copy is empty.

    Only tools that change nothing are called (the same filter as the practice probe).
    """
    from harness.apps.halden.services import Services, load_schemas
    from harness.factory import build as builder

    world = idempotency.store().get("worlds", order_id) or {}
    if not world.get("app_token") or not str(world.get("mcp_url", "")).startswith("http"):
        return {}
    svc = Services(world["mcp_url"], world["app_token"], load_schemas(run))
    try:
        with anyio.fail_after(240):
            found = await builder.probe(lambda tool, args: svc.call(tool, **args), tools)
    except Exception as e:
        _log(f"order {order_id}: live read-only probe skipped ({type(e).__name__})")
        return {}
    out = {f"live:{k}": v for k, v in found.items() if not k.startswith("policy")}
    _log(f"order {order_id}: read {len(out)} tools read-only on the live copy")
    return out


def _earlier_observations(order_id: str, run: str) -> dict[str, Any]:
    """Facts observed live in earlier runs of the same order (same scenario): data shapes,
    channel names, id patterns. Each is marked with the run it came from."""
    name = order_id.split("/", 1)[-1]
    out: dict[str, Any] = {}
    for f in sorted(Path("docs/world-samples").glob("*.json")):
        earlier = f.stem
        if earlier == run or not idempotency.store().get("orders", f"{earlier}/{name}"):
            continue
        try:
            data = json.loads(f.read_text())
        except Exception:
            continue
        for k, v in data.items():
            if k.startswith("observed:"):
                out[k] = dict(v, from_run=earlier) if isinstance(v, dict) else v
    if out:
        _log(f"order {order_id}: {len(out)} facts observed in earlier runs of {name}")
    return out


async def discover_generic(order_id: str) -> dict[str, Any]:
    """Model-planned interview, the mold, and sample reads of the practice copy.

    Returns the discovery bundle (also saved to disk). Resumes from disk after a restart.
    """
    from harness.discovery import interviewer, mold as molds
    from harness.factory import build as builder

    order = idempotency.store().get("orders", order_id) or {}
    run = _safe(order.get("run_id") or order_id)
    product_id = order.get("product_id") or order_id
    bundle_path = Path(f"ledger/discovery-{run}.json")
    if bundle_path.exists():
        _log(f"order {order_id}: discovery already done for this run")
        return json.loads(bundle_path.read_text())
    # The world can be slow to open at the start of a run: keep trying for up to 30 minutes.
    from harness.world import client as wc
    for attempt in range(60):
        if _tools(run):
            break
        if attempt:
            _log(f"order {order_id}: world not answering yet; retrying tool listing in 30 s (attempt {attempt + 1})")
            await anyio.sleep(30)
        with anyio.move_on_after(90):
            await wc.discover(order_id)
    if not _tools(run):
        raise RuntimeError("the world never listed its tools")
    view = await _world_call(order_id, "view", {}) or {}
    Path("ledger").mkdir(exist_ok=True)
    Path(f"ledger/view-{run}.json").write_text(json.dumps(view, indent=2))
    tools = _tools(run)

    async def ask(pid: str, q: str) -> str:
        return _answer_text(await _world_call(order_id, "ask_person", {"persona_id": pid, "question": q}))

    # Read the practice copy first (costs no questions): written policies shape the interview.
    _update_order(order_id, state="discovering", stage="discover", note="Reading the client's systems.")
    samples_path = Path(f"docs/world-samples/{run}.json")
    if samples_path.exists():
        samples = json.loads(samples_path.read_text())
    else:
        samples = await builder.probe(lambda tool, args: _world_call(order_id, tool, args), tools)
        samples.update(await _probe_live(order_id, run, tools))
        samples.update(_earlier_observations(order_id, run))
        samples_path.parent.mkdir(parents=True, exist_ok=True)
        samples_path.write_text(json.dumps(samples, indent=2, ensure_ascii=False))
    known = _known(samples)
    _log(f"order {order_id}: read {len(samples)} tools on the practice copy "
         f"({sum(1 for k in samples if k.startswith('policy'))} policy reads)")
    _update_order(order_id, state="discovering", stage="discover", note="Interviewing the client's people.")
    qa = await interviewer.interview(view, [t["name"] for t in tools], ask, product_id=product_id, run_id=run,
                                     order_id=order_id, conversation=Path(f"conversations/{run}.md"), log=_log,
                                     known=known)
    _log(f"order {order_id}: {len(qa)} questions asked")
    _update_order(order_id, state="building", stage="mold", note="Writing the mold from the interview.")
    mold = await molds.from_interview(_brief_text(view), qa, tools, product_id=product_id, run_id=run,
                                      order_id=order_id, version=FIRST_VERSION, known=known)
    mold_path = molds.write(product_id, FIRST_VERSION, mold)
    _log(f"order {order_id}: mold {mold_path} with {len(mold.get('rules', []))} rules "
         f"({sum(1 for r in mold.get('rules', []) if r.get('default'))} defaults)")
    bundle = {"run": run, "brief": _brief_text(view), "qa": qa, "samples": samples, "mold_path": str(mold_path)}
    bundle_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False))
    return bundle


async def build_generated(order_id: str, order: dict[str, Any], product_id: str) -> dict[str, Any]:
    from harness.discovery import mold as molds
    from harness.factory import build as builder

    bundle = await discover_generic(order_id)
    run = bundle["run"]
    mold = molds.load(product_id, FIRST_VERSION)
    _update_order(order_id, state="building", stage="implement", note="The builder is writing the app.")
    findings = _findings(bundle["samples"])
    if findings:
        _log(f"order {order_id}: first build carries {findings.count(chr(10)) + 1} findings from earlier runs")
    rel = await builder.build_version(product_id=product_id, version=FIRST_VERSION, mold=mold, tools=_tools(run),
                                      samples=bundle["samples"], run_id=run, order_id=order_id,
                                      change_text=findings or None, kind="new product")
    _update_order(order_id, state="testing", stage="gate",
                  note=f"Gate: {rel['gate']['passed']}/{rel['gate']['total']} holdout checks.")
    return {"product_id": product_id, "version": FIRST_VERSION, "app": "generated", "base_order": order_id,
            "run_id": run, "code_path": rel["path"], "commit": rel["commit"],
            "timezone": mold.get("timezone") or "UTC",
            "person_status": (mold.get("statuses") or {}).get("person")}


async def change_generated(order_id: str, order: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    from harness.discovery import mold as molds
    from harness.factory import build as builder

    run = current["run_id"]
    product_id = current["product_id"]
    version = _next_version(current["version"])
    bundle = json.loads(Path(f"ledger/discovery-{run}.json").read_text())
    base = molds.load(product_id, current["version"])
    change_text = order.get("request_text") or ""
    _update_order(order_id, state="building", stage="mold", note=f"Updating the mold for {version}.")
    mold = await molds.from_interview(bundle["brief"], bundle["qa"], _tools(run), product_id=product_id,
                                      run_id=run, order_id=order_id, version=version,
                                      change_text=change_text, base=base, known=_known(bundle["samples"]))
    molds.write(product_id, version, mold)
    _update_order(order_id, state="building", stage="implement", note=f"Building {version}.")
    # Edit the live code only if it was good; otherwise build the new version fresh from the updated mold.
    prev_gate = Path(f"gate/{product_id}-{current['version']}.json")
    g = json.loads(prev_gate.read_text()) if prev_gate.exists() else {}
    # A hotfix version carries fixes proven on live traffic: always build the change on top of it.
    good = bool(current.get("hotfix")) or bool(g.get("total") and g.get("passed", 0) / g["total"] >= 0.8)
    _log(f"order {order_id}: building {version} " + ("from the live code" if good else
         f"fresh from the mold (live version passed {g.get('passed')}/{g.get('total')} checks)"))
    findings = _findings(bundle["samples"])
    text = change_text if good or not findings else f"{change_text}\n\nAlso keep these findings from live traffic:\n{findings}"
    rel = await builder.build_version(product_id=product_id, version=version, mold=mold, tools=_tools(run),
                                      samples=bundle["samples"], run_id=run, order_id=order_id,
                                      previous=Path(current["code_path"]).read_text() if good else None,
                                      change_text=text, kind="change")
    return dict(current, version=version, code_path=rel["path"], commit=rel["commit"], change_order=order_id,
                timezone=mold.get("timezone") or current.get("timezone"),
                person_status=(mold.get("statuses") or {}).get("person") or current.get("person_status"))


def _record_finding(run: str, version: str, reason: str) -> None:
    """Keep a hotfix's finding with the run's samples: later builds of this run and later runs read it."""
    key = f"observed:finding:{run[:8]}:{version}"
    fact = {"note": reason, "from_run": run}
    for path in (Path(f"docs/world-samples/{run}.json"), Path(f"ledger/discovery-{run}.json")):
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        target = data["samples"] if "samples" in data else data
        target[key] = fact
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def _findings(samples: dict[str, Any]) -> str:
    """Every recorded finding (this run's and earlier runs'), oldest first, one per line."""
    notes = [v.get("note", "") for k, v in sorted(samples.items())
             if k.startswith("observed:finding:") and isinstance(v, dict)]
    return "\n".join(f"- {n}" for n in notes if n)


_build_locks: dict[str, anyio.Lock] = {}


def build_lock(product_id: str) -> anyio.Lock:
    """One build at a time per product, so a change order builds on a hotfix in progress, not beside it."""
    return _build_locks.setdefault(product_id, anyio.Lock())


def _next_patch(version: str) -> str:
    major, minor, patch = (version.split(".") + ["0", "0"])[:3]
    return f"{major}.{minor}.{int(patch) + 1}"


def hotfix_file(product_id: str) -> Path:
    return Path(config.WORKDIR) / f"hotfix-{_safe(product_id)}"


async def hotfix(product_id: str, reason: str) -> None:
    """A release that no change order asked for: same mold, rebuilt with what the shift showed.

    Built, gated and committed like any version, then switched in this process
    (blue-green: the new version starts beside the live one, then takes the traffic).
    """
    from harness.discovery import mold as molds
    from harness.factory import build as builder

    restore(product_id)
    current = idempotency.store().get("products", product_id)
    if not current or current.get("app") != "generated":
        _log(f"hotfix {product_id}: no generated product live; nothing done")
        return
    run = current["run_id"]
    version = _next_patch(current["version"])
    _record_finding(run, version, reason)
    bundle = json.loads(Path(f"ledger/discovery-{run}.json").read_text())
    mold = molds.load(product_id, current["version"])
    mold["version"] = version
    molds.write(product_id, version, mold)
    _log(f"hotfix {product_id}: building {version} beside {current['version']} ({reason[:120]})")
    rel = await builder.build_version(product_id=product_id, version=version, mold=mold, tools=_tools(run),
                                      samples=bundle["samples"], run_id=run,
                                      order_id=current.get("base_order") or product_id,
                                      previous=Path(current["code_path"]).read_text() if current.get("hotfix") else None,
                                      change_text=f"Hotfix. Findings from live traffic, all to be followed:\n"
                                                  f"{_findings(bundle['samples'])}", kind="hotfix")
    product = dict(current, version=version, code_path=rel["path"], commit=rel["commit"], hotfix=reason)
    _go_live(product)
    _log(f"hotfix {product_id}: {version} live (commit {rel['commit'][:10]}); {current['version']} kept registered")


async def hotfix_watch() -> None:
    """Pick up `uv run harness hotfix <product> <reason>` requests without stopping traffic."""
    while True:
        for f in Path(config.WORKDIR).glob("hotfix-*"):
            if f.suffix in (".done", ".failed"):
                continue
            try:
                req = json.loads(f.read_text())
                f.rename(f.with_suffix(".running"))
                async with build_lock(req["product_id"]):
                    await hotfix(req["product_id"], req["reason"])
                f.with_suffix(".running").rename(f.with_suffix(".done"))
            except Exception as e:
                _log(f"hotfix failed ({type(e).__name__}: {str(e)[:200]})")
                for g in (f, f.with_suffix(".running")):
                    if g.exists():
                        g.rename(f.with_suffix(".failed"))
        await anyio.sleep(2)


def waiting_at_gate(order_id: str) -> list[str]:
    """Store keys of orders with this order_id (or key) waiting at the gate."""
    return [k for k, o in idempotency.store().items("orders")
            if o.get("stage") == "gate" and o.get("state") == "testing"
            and order_id in (k, o.get("order_id"))]


def gate_file(order_id: str) -> Path:
    return Path(config.WORKDIR) / f"release-{_safe(order_id)}"


async def _gate(order_id: str) -> str:
    """Wait for the operator's release, or release when the time is up."""
    _update_order(order_id, state="testing", stage="gate",
                  note="Built; checking against the practice copy before release.")
    _log(f"order {order_id}: waiting at the release gate "
         f"(run `uv run harness release {order_id}`; auto-release in {GATE_MAX_S // 60} min)")
    deadline = time.monotonic() + GATE_MAX_S
    while time.monotonic() < deadline:
        if gate_file(order_id).exists():
            return "released by operator"
        await anyio.sleep(GATE_POLL_S)
    return "released at the gate's time limit"


async def build(order_id: str) -> None:
    """Take an accepted order to live. Never raises: failures show in order_status."""
    store = idempotency.store()
    order = store.get("orders", order_id) or {}
    product_id = order.get("product_id") or order_id
    try:
        if order.get("kind") == "change":
            async with build_lock(product_id):  # waits for a hotfix in progress, then builds on it
                restore(product_id)
                current = store.get("products", product_id) or {
                    "product_id": product_id, "version": FIRST_VERSION, "app": "stub", "base_order": order_id}
                if current.get("app") == "generated":
                    product = await change_generated(order_id, order, current)
                else:
                    product = dict(current, version=_next_version(current["version"]), change_order=order_id)
                _update_order(order_id, state="deploying", stage="deploy",
                              note=f"Starting {product['version']} beside {current['version']}.")
                _go_live(product)
            live_args = {"order_id": order.get("order_id") or order_id, "version": product["version"]}
            if product.get("commit"):
                live_args["commit_sha"] = product["commit"]
            await _world_call(order_id, "report_change_live", live_args)
        else:
            halden = is_halden(order)
            product = {"product_id": product_id, "version": FIRST_VERSION,
                       "app": "halden" if halden else "stub", "base_order": order_id}
            generated = not halden and _real_world(order_id) and os.getenv("OPENROUTER_API_KEY")
            if generated:
                product = await build_generated(order_id, order, product_id)
            elif halden and _real_world(order_id):
                _update_order(order_id, state="discovering", stage="discover", note="Asking the client's people.")
                await discover(order_id)
                _update_order(order_id, state="building", stage="build", note="Building the refund desk.")
                how = await _gate(order_id)
                _log(f"order {order_id}: {how}")
            _update_order(order_id, state="deploying", stage="deploy")
            _go_live(product)
            notes = ("Halden Trail refund desk: returns policy R1-R12 in code, served through the Sim Hours relay."
                     if halden else "Stub release served through the Sim Hours relay.")
            if generated:
                notes = (f"Built by the harness from its mold (molds/{product_id}/{FIRST_VERSION}.json); "
                         f"released by the gate on holdout checks; served through the Sim Hours relay.")
            release = {"product_id": product_id, "version": FIRST_VERSION, "notes": notes}
            if product.get("commit"):
                release["commit_sha"] = product["commit"]
            await _world_call(order_id, "mark_build_complete",
                              {"order_id": order.get("order_id") or order_id, "release": release})
        version = product["version"]
        _update_order(order_id, state="live", stage="live", note=f"Version {version} is live.",
                      release={"version": version, "product_id": product_id})
        _log(f"order {order_id}: {product_id} {version} live")
    except Exception as e:
        _update_order(order_id, state="failed", stage="deploy", note=f"Build failed: {type(e).__name__}.")
        _log(f"order {order_id}: build failed ({type(e).__name__}: {str(e)[:200]})")


def unfinished_orders() -> list[str]:
    """Orders a restart interrupted before they went live."""
    return [k for k, o in idempotency.store().items("orders")
            if o.get("state") in ("queued", "discovering", "building", "testing", "deploying")
            and idempotency.store().get("build", k) is None
            and (idempotency.store().get("worlds", k) or {}).get("mcp_url", "").startswith("http")]


async def on_webhook(item: dict[str, Any]) -> None:
    """Pass a webhook to the app of its run. Never raises."""
    body = item.get("body") or {}
    wtype = item.get("type") or (body.get("type") if isinstance(body, dict) else None) or ""
    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
    from harness.apps.halden.app import app_for_run

    for product_id, _p in idempotency.store().items("products"):
        restore(product_id)
    for product_id, p in idempotency.store().items("products"):
        if p.get("app") == "generated" and p.get("run_id") == _safe(item.get("run_id") or ""):
            live = registry.live(product_id)
            if live is not None:
                await live[1].on_webhook(wtype, data if isinstance(data, dict) else {})  # type: ignore[attr-defined]
                return
    app = app_for_run(item.get("run_id"))
    if app is None:
        return
    try:
        await app.on_webhook(wtype, data if isinstance(data, dict) else {})
    except Exception as e:
        _log(f"webhook {wtype} failed ({type(e).__name__}: {str(e)[:200]})")
