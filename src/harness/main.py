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
    parser.add_argument(
        "command",
        nargs="*",
        help="`release <order_id>`: open the release gate for an order waiting in testing",
    )
    args = parser.parse_args()

    if args.command:
        if len(args.command) == 2 and args.command[0] == "release":
            from harness.factory import stages

            keys = stages.waiting_at_gate(args.command[1])
            if not keys:
                raise SystemExit(f"no order {args.command[1]} is waiting at the release gate")
            for key in keys:
                path = stages.gate_file(key)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("released\n")
                print(f"release gate opened for {key}")
            return
        if len(args.command) >= 3 and args.command[0] == "hotfix":
            import json as _json

            from harness.factory import stages

            path = stages.hotfix_file(args.command[1])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_json.dumps({"product_id": args.command[1], "reason": " ".join(args.command[2:])}))
            print(f"hotfix requested for {args.command[1]}; the running worker builds and switches it")
            return
        if len(args.command) == 2 and args.command[0] == "publish":
            from harness.factory import repos

            repos.publish(args.command[1])
            return
        raise SystemExit("usage: harness [--list-tools] | harness release <order_id> | harness publish <product_id> | "
                         "harness hotfix <product_id> <reason>")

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
