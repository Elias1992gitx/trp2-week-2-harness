"""Knows which version of each product is live."""

from collections.abc import Awaitable, Callable
from typing import Any

# An app version: takes a delivery's args, returns {status, summary?}.
App = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]

_versions: dict[str, dict[str, App]] = {}
_live: dict[str, str] = {}


def register(product_id: str, version: str, app: App) -> None:
    """Make a version available (not yet live)."""
    _versions.setdefault(product_id, {})[version] = app


def set_live(product_id: str, version: str) -> None:
    """Switch traffic to a registered version. Takes effect for the next delivery."""
    if version not in _versions.get(product_id, {}):
        raise KeyError(f"{product_id} {version} is not registered")
    _live[product_id] = version


def live(product_id: str) -> tuple[str, App] | None:
    """The live version and its app, or None when the product has no live version."""
    version = _live.get(product_id)
    if version is None:
        return None
    return version, _versions[product_id][version]


def reset() -> None:
    """Forget every product (tests)."""
    _versions.clear()
    _live.clear()
