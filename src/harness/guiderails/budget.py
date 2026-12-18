"""Model budget and kill switch.

Every model call checks the spend recorded in the ledger against
HARNESS_BUDGET_USD (default $2.50, under the key's $3 weekly limit). The kill
switch is a file: WORKDIR/KILL stops every further model call.
"""

from __future__ import annotations

import os
from pathlib import Path

from harness import config
from harness.factory import ledger

BUDGET_USD = float(os.getenv("HARNESS_BUDGET_USD", "2.50"))


class BudgetExceeded(RuntimeError):
    pass


def kill_file() -> Path:
    return Path(config.WORKDIR) / "KILL"


def check(estimate_usd: float = 0.0) -> None:
    if kill_file().exists():
        raise BudgetExceeded("kill switch is on")
    spent = ledger.total_cost()
    if spent + estimate_usd > BUDGET_USD:
        raise BudgetExceeded(f"budget ${BUDGET_USD:.2f} would be exceeded (spent ${spent:.4f})")
