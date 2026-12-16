"""Same request_id, order_id or webhook-id twice returns the first result and changes nothing.

Results are kept in a small SQLite file under HARNESS_WORKDIR, so a restart mid-run
still answers repeats with the first result.
"""

import json
import os
import sqlite3
from collections.abc import Awaitable, Callable
from typing import Any

import anyio

from harness import config


class Store:
    """A namespaced key-value store of JSON values."""

    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS kv (ns TEXT, key TEXT, value TEXT, PRIMARY KEY (ns, key))"
        )
        os.chmod(path, 0o600)  # holds run tokens: owner-only

    def get(self, ns: str, key: str) -> Any | None:
        row = self.db.execute("SELECT value FROM kv WHERE ns = ? AND key = ?", (ns, key)).fetchone()
        return json.loads(row[0]) if row else None

    def items(self, ns: str) -> list[tuple[str, Any]]:
        rows = self.db.execute("SELECT key, value FROM kv WHERE ns = ?", (ns,)).fetchall()
        return [(k, json.loads(v)) for k, v in rows]

    def delete(self, ns: str, key: str) -> None:
        self.db.execute("DELETE FROM kv WHERE ns = ? AND key = ?", (ns, key))

    def put(self, ns: str, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO kv (ns, key, value) VALUES (?, ?, ?)", (ns, key, json.dumps(value))
        )


_store: Store | None = None
_inflight: dict[tuple[str, str], anyio.Event] = {}


def store() -> Store:
    global _store
    if _store is None:
        _store = Store(os.path.join(config.WORKDIR, "state.db"))
    return _store


def use_store(s: Store) -> None:
    """Swap the store (tests)."""
    global _store
    _store = s
    _inflight.clear()


async def once(ns: str, key: str, fn: Callable[[], Awaitable[Any]]) -> Any:
    """Run fn once per (ns, key); every repeat, even a concurrent one, gets the first result.

    A failed run is not stored, so a later repeat may try again.
    """
    cached = store().get(ns, key)
    if cached is not None:
        return cached
    event = _inflight.get((ns, key))
    if event is not None:
        await event.wait()
        cached = store().get(ns, key)
        if cached is not None:
            return cached
    event = anyio.Event()
    _inflight[(ns, key)] = event
    try:
        result = await fn()
        store().put(ns, key, result)
        return result
    finally:
        _inflight.pop((ns, key), None)
        event.set()
