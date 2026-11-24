"""Orchestrator — stub. Real logic built Dec 3-10 (hackathon).

The gatekeeper: only lets the Executor act when the Safety Agent
says the token is not AVOID and the Scout Agent says PASS.
See SPEC.md in this folder for the gate rule.
"""

from agents.safety.agent import SafetyReport, screen_token
from agents.scout.agent import ScoutReport, screen_wallet
from agents.executor.agent import TradePlan, execute


def decide(safety: SafetyReport, scout: ScoutReport) -> tuple[bool, str]:
    """The gate rule. Never overridden."""
    if safety.verdict == "AVOID":
        return False, f"Blocked: token is AVOID — {'; '.join(safety.reasons)}"
    if scout.verdict != "PASS":
        return False, f"Blocked: wallet pattern FAIL — {'; '.join(scout.reasons)}"
    return True, "Approved: both agents cleared it."


def run_request(token_address: str, chain: str, wallet: str, plan: TradePlan):
    """TODO (Dec 6-8): wire the full flow — screen token, screen wallet,
    checker step (second agent verifies the first agent's claims),
    gate, then execute or block with reasons.
    """
    raise NotImplementedError("Built during the hackathon — see SPEC.md")


if __name__ == "__main__":
    print("Orchestrator stub — build starts Dec 3.")
