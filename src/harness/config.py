"""Loads settings from the environment (.env)."""

import os

from dotenv import load_dotenv

load_dotenv()

SIMHOURS_RELAY_URL = os.getenv("SIMHOURS_RELAY_URL", "")
SIMHOURS_RELAY_KEY = os.getenv("SIMHOURS_RELAY_KEY", "")
WORKDIR = os.getenv("HARNESS_WORKDIR", "workspace")
