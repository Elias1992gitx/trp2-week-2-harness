"""Entry point: `uv run harness` (or `uv run harness --list-tools`)."""

import argparse

import anyio

from harness import config
from harness.frontdoor import relay


def run() -> None:
    parser = argparse.ArgumentParser(prog="harness")
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="print the Sim Hours relay tools and their schemas, then exit",
    )
    args = parser.parse_args()

    if not config.SIMHOURS_RELAY_KEY:
        raise SystemExit(
            "SIMHOURS_RELAY_KEY is not set. Copy .env.example to .env and fill it in."
        )

    if args.list_tools:
        anyio.run(relay.list_tools)
        return

    try:
        anyio.run(relay.serve)
    except KeyboardInterrupt:
        print("stopped")
