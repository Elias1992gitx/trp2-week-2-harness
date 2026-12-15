"""Entry point: `uv run harness`."""

from harness import config


def run() -> None:
    if not config.SIMHOURS_RELAY_KEY:
        raise SystemExit("SIMHOURS_RELAY_KEY is not set. Copy .env.example to .env and fill it in.")
    print("Harness skeleton: front door not implemented yet.")
