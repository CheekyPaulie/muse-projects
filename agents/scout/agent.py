"""Scout Agent — stub. Real logic is built Dec 3-10 (hackathon).

Screens a wallet address and returns a study-only verdict:
PASS / FAIL + reasons. Analysis only — never trades, never copies,
never publishes. See SPEC.md in this folder.
"""

from dataclasses import dataclass


@dataclass
class ScoutReport:
    wallet: str
    verdict: str  # PASS | FAIL
    reasons: list[str]
    checks: dict[str, str]  # check name -> result


def screen_wallet(wallet_address: str) -> ScoutReport:
    """TODO (Dec 6-7): implement the checks from SPEC.md.
    1. 30d realized PnL, 2. win rate, 3. 7d PnL, 4. tokens created,
    5. wallet age, 6. KOL/bot tags, 7. trade-count sanity,
    8. green-day consistency (10/14 bar).
    """
    raise NotImplementedError("Built during the hackathon — see SPEC.md")


if __name__ == "__main__":
    print("Scout Agent stub — build starts Dec 3.")
