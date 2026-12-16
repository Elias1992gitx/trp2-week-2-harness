"""Handlers for the four contract tools."""

from typing import Any

HARNESS_NAME = "trp2-week-2-harness"
HARNESS_VERSION = "0.1.0"


class ToolError(Exception):
    """A contract-level error returned to Sim Hours as {code, message}."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message


async def describe(args: dict[str, Any]) -> dict[str, Any]:
    """Health check. Must answer within 5 s."""
    return {
        "contract_version": "1",
        "name": HARNESS_NAME,
        "version": HARNESS_VERSION,
    }


HANDLERS = {
    "describe": describe,
}


async def handle(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    handler = HANDLERS.get(tool)
    if handler is None:
        raise ToolError("not_implemented", f"tool {tool!r} is not implemented yet")
    return await handler(args)
