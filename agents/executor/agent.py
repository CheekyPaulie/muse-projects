"""Executor Agent (Uniswap DCA) — stub. Real logic built Dec 3-10.

Executes an approved trade plan through the Uniswap API, with
guardrails. Paper / testnet mode in the demo — no real funds.
Only acts on a plan the Orchestrator approved. See SPEC.md.
"""

from dataclasses import dataclass


@dataclass
class TradePlan:
    token: str
    chain: str
    amount_usd: float
    schedule: str  # e.g. "daily x 7"


@dataclass
class ExecutionResult:
    executed: bool
    reason: str
    price: float | None = None


def execute(plan: TradePlan, paper_mode: bool = True) -> ExecutionResult:
    """TODO (Dec 8): implement the flow from SPEC.md.
    1. fetch price + liquidity (Uniswap API), 2. check guardrails
    (size, slippage, daily cap), 3. execute or abort with a reason,
    4. report back.
    """
    raise NotImplementedError("Built during the hackathon — see SPEC.md")


if __name__ == "__main__":
    print("Executor stub — build starts Dec 3.")
