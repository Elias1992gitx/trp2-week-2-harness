"""Serves one released version of a generated product."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from harness.apps.generated.runtime import Svc, load_module, safe_handoff
from harness.apps.halden.services import Services, load_schemas
from harness.traffic import idempotency


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


class GeneratedApp:
    def __init__(self, product: dict[str, Any]) -> None:
        self.product = product
        self.product_id = product["product_id"]
        self.version = product["version"]
        self.base_order = product["base_order"]           # "<run>/<order_id>"
        self.run_id = product.get("run_id") or self.base_order.split("/")[0]
        self.tz = product.get("timezone") or "UTC"
        self.person_status = product.get("person_status")
        self.module = load_module(Path(product["code_path"]))

    def _svc(self, virtual_now: str | None) -> Svc:
        world = idempotency.store().get("worlds", self.base_order) or {}
        services = Services(world.get("mcp_url", ""), world.get("app_token", ""), load_schemas(self.run_id))
        # One scope per run and product, shared by every version: a key acted on by 1.0.0
        # is not acted on again by 1.1.0 during or after the switch.
        return Svc(services, scope=f"{self.run_id}/{self.product_id}", tz=self.tz, virtual_now=virtual_now,
                   product_id=self.product_id, run_id=self.run_id, version=self.version)

    async def __call__(self, args: dict[str, Any]) -> dict[str, Any]:
        delivery = {k: args.get(k) for k in ("kind", "request_id", "virtual_now", "payload")}
        delivery["payload"] = delivery.get("payload") or {}
        svc = self._svc(args.get("virtual_now"))
        try:
            out = await self.module.handle(delivery, svc)
            if not isinstance(out, dict) or out.get("status") not in ("handled", "deferred", "rejected"):
                out = {"status": "handled", "summary": str(out)[:2000]}
        except Exception as e:
            _log(f"{self.product_id} {self.version}: handle failed ({type(e).__name__}: {str(e)[:160]}); handing to a person")
            out = await safe_handoff(svc, delivery, self.person_status, type(e).__name__)
        out["summary"] = str(out.get("summary") or "")[:2000]
        _log(f"{delivery.get('kind')} {(delivery['payload'] or {}).get('ticket_id') or ''}: "
             f"{out['status']} - {out['summary'][:140]} ({self.version})")
        return out

    async def on_webhook(self, event_type: str, data: dict[str, Any]) -> None:
        fn = getattr(self.module, "on_webhook", None)
        if fn is None:
            return
        svc = self._svc(None)
        try:
            await fn(event_type, data, svc)
            _log(f"webhook {event_type} handled by {self.version}")
        except Exception as e:
            _log(f"webhook {event_type} failed in {self.version} ({type(e).__name__}: {str(e)[:160]})")
