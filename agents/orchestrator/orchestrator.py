"""Orchestrator — the gate. Built Dec 5, 2026 (ETHGlobal Agentic Markets).

The gatekeeper: it takes a user's trade plan, sends it to the Safety
Agent (screens the token) and the Scout Agent (screens the wallet
pattern), and only lets the Executor act when BOTH clear it.

THE GATE RULE (plan doc + SPEC — unambiguous, never overridden):
    trade approved  <=>  Safety verdict == SAFE (complete report)
                         AND Scout verdict == PASS (complete report)
                         AND all guardrails pass
That means:
  - SAFE + PASS  -> approved
  - SAFE + FAIL  -> BLOCKED (wallet pattern failed)
  - AVOID + PASS -> BLOCKED (token is AVOID)
  - WATCH + PASS -> BLOCKED, held for review. WATCH is never approved:
    Safety uses WATCH both for known caution flags and for missing
    evidence (UNKNOWN), and the gate approves on neither. The WATCH
    reasons are always shown on the card so the user sees what was
    held. (Changed Dec 6, 2026, on the DOT review: the previous rule
    approved WATCH + PASS with a halved leg.)
  - Any incomplete report, or a verdict outside SAFE/WATCH/AVOID or
    PASS/FAIL, -> BLOCKED. The gate validates report completeness
    independently of the verdict functions, and it enforces the
    verdict itself: every required Safety check must be PASS and every
    required Scout check must be PASS. A report whose verdict string
    says SAFE/PASS while its checks say otherwise is BLOCKED.
    (Hardened Dec 6, 2026, on Dot's re-review: the gate used to trust
    the verdict labels and only check that statuses were recognized.)

CHECKER STEP (Gensyn AXL track — peer-to-peer verification, visible):
before the gate, BOTH screens are re-run fresh a second time and the
verdicts must agree with the first pass. Separately, Safety's verdict
must be corroborated by at least two independent data sources among
Sourcify / GoPlus / honeypot.is / DexScreener / on-chain RPC (Safety
already draws on all five; the checker surfaces which ones agreed).
If the two passes disagree, or the verdict rests on a single source,
the trade is BLOCKED and the disagreement is shown — disagreement is
a feature, and it is the demo's best moment.

HARD RULES:
  - Never overrides a Safety AVOID or a Scout FAIL.
  - Never invents a trade plan — plans come from the user (CLI args).
  - A screening failure (API/RPC down) fails CLOSED: blocked, with
    the error as the reason. No verdict without evidence.
  - Everything is logged: every verdict, checker result, gate
    decision, and execution goes to agents/orchestrator/runs/ as
    JSONL, one event per line, timestamped (ET).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from agents.common import chain_config  # noqa: F401  (kept for callers)
from agents.executor.agent import TradePlan, execute
from agents.safety.agent import SafetyReport, screen_token
from agents.scout.agent import ScoutReport, screen_wallet

ET = ZoneInfo("America/New_York")
HERE = Path(__file__).parent
RUNS_DIR = HERE / "runs"

# Which independent data source stands behind each Safety check.
# Safety draws on five sources; a verdict that rests on only one of
# them is not corroborated and the checker blocks the trade.
CHECK_SOURCES = {
    "contract_verified": {"Sourcify"},
    "holder_concentration": {"GoPlus"},
    "deployer_history": {"GoPlus", "RPC"},
    "mint_pause_blacklist": {"RPC"},
    "governance": {"RPC"},
    "oracle_liveness": {"DexScreener", "RPC"},
    "liquidity": {"DexScreener"},
    "honeypot": {"GoPlus", "honeypot.is", "RPC"},
}

# Demo fixtures — real addresses, verified Dec 3-4. These are the
# demo's inputs, not hard-coded verdicts: every verdict below is
# computed live by Safety/Scout at run time.
DEMO_WALLET = "CccSh2xwBvmiwiUwZRjQvktwTQHz8yypSPCKM3tHy1eU"
DEMO_SNAPSHOT = Path(__file__).parent.parent / "scout" / "fixtures" / "cccsh2xw-2026-11-19.json"
WETH_BASE = "0x4200000000000000000000000000000000000006"
CRD_ETH = "0x2a05c149c47a4a7c840cd3cf575c7f6bf08989df"
USDC_ETH = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
WETH_ETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"


@dataclass
class GateDecision:
    approved: bool
    reason: str
    caution: str | None = None  # unused since Dec 6, 2026: WATCH no longer approves


# Report completeness, checked independently at the gate. The verdict
# functions enforce this themselves; this is a second check at the
# point where money moves, so a hand-built report that claims SAFE or
# PASS on a partial set of checks cannot reach the Executor.
SAFETY_REQUIRED_CHECKS = (
    "contract_verified",
    "holder_concentration",
    "deployer_history",
    "mint_pause_blacklist",
    "governance",
    "oracle_liveness",
    "liquidity",
    "honeypot",
)
SCOUT_REQUIRED_CHECKS = (
    "pnl_30d",
    "win_rate",
    "pnl_7d",
    "tokens_created",
    "wallet_age",
    "tags",
    "trade_count",
    "green_days",
)
SAFETY_ALLOWED_STATUSES = {"PASS", "FAIL", "WATCH", "UNKNOWN"}
SCOUT_ALLOWED_STATUSES = {"PASS", "FAIL", "UNKNOWN"}


_STATUS_RE = re.compile(r"^\s*([A-Z]+)\s*:")


def _report_statuses(checks: dict | None) -> dict[str, str | None]:
    """Parse the 'STATUS: detail' strings in a report's checks dict.

    Strict on purpose (Dot re-review, Dec 6, 2026): a value that is not
    a string, or a string without a 'STATUS:' prefix, parses to None
    instead of a status. The old version called .split() on whatever it
    was handed, so an object with a crafted split() could fake a PASS.
    """
    out: dict[str, str | None] = {}
    for name, result in (checks or {}).items():
        if not isinstance(result, str):
            out[name] = None
            continue
        match = _STATUS_RE.match(result)
        out[name] = match.group(1) if match else None
    return out


def _reports_complete(safety: SafetyReport, scout: SafetyReport) -> bool:
    """True only if both reports carry every required check with a
    recognized status. A report that fails this cannot approve a trade,
    whatever verdict string it carries."""
    s = _report_statuses(getattr(safety, "checks", None))
    if any(name not in s for name in SAFETY_REQUIRED_CHECKS):
        return False
    if any(s.get(name) not in SAFETY_ALLOWED_STATUSES for name in SAFETY_REQUIRED_CHECKS):
        return False
    w = _report_statuses(getattr(scout, "checks", None))
    if any(name not in w for name in SCOUT_REQUIRED_CHECKS):
        return False
    if any(w.get(name) not in SCOUT_ALLOWED_STATUSES for name in SCOUT_REQUIRED_CHECKS):
        return False
    return True


def decide(safety: SafetyReport, scout: ScoutReport) -> tuple[bool, str]:
    """The gate rule. Never overridden.

    Approval requires a COMPLETE Safety SAFE and a COMPLETE Scout PASS.
    WATCH is held for review — it never approves, including a WATCH
    that comes from missing evidence (UNKNOWN). AVOID, any Scout
    non-PASS, an unknown verdict, or an incomplete report is blocked.
    (DOT review, Dec 6, 2026: the previous rule approved WATCH + PASS.)

    The gate does not trust the verdict labels: after the completeness
    check it enforces that every required check is actually PASS on
    both sides, so a hand-built report that claims SAFE/PASS while its
    checks say otherwise is blocked. (Dot re-review, Dec 6, 2026.)
    """
    if safety.verdict not in ("SAFE", "WATCH", "AVOID"):
        return False, f"Blocked: unrecognized Safety verdict {safety.verdict!r} — no verdict without evidence"
    if safety.verdict == "AVOID":
        return False, f"Blocked: token is AVOID — {'; '.join(safety.reasons)}"
    if scout.verdict == "FAIL":
        return False, f"Blocked: wallet pattern FAIL — {'; '.join(scout.reasons)}"
    if not _reports_complete(safety, scout):
        return False, ("Blocked: incomplete screening report — a verdict must rest on "
                       "all 8 Safety checks and all 8 Scout checks with recognized statuses")
    s = _report_statuses(getattr(safety, "checks", None))
    if any(s.get(name) != "PASS" for name in SAFETY_REQUIRED_CHECKS):
        bad = [n for n in SAFETY_REQUIRED_CHECKS if s.get(n) != "PASS"]
        return False, (f"Blocked: Safety report is not all PASS — "
                       f"{', '.join(bad)} did not pass, whatever the verdict says")
    w = _report_statuses(getattr(scout, "checks", None))
    if any(w.get(name) != "PASS" for name in SCOUT_REQUIRED_CHECKS):
        bad = [n for n in SCOUT_REQUIRED_CHECKS if w.get(n) != "PASS"]
        return False, (f"Blocked: Scout report is not all PASS — "
                       f"{', '.join(bad)} did not pass, whatever the verdict says")
    if safety.verdict == "WATCH":
        return False, (f"Blocked: token is WATCH — held for review, not approved. "
                       f"{'; '.join(safety.reasons[:2])}")
    if scout.verdict != "PASS":
        return False, f"Blocked: unrecognized Scout verdict {scout.verdict!r} — no verdict without evidence"
    return True, "Approved: Safety SAFE and Scout PASS, both complete."


def corroborating_sources(safety: SafetyReport) -> set[str]:
    """Distinct independent data sources behind Safety's checks that
    actually ran. A check whose result starts with UNKNOWN/ERROR did
    not run and contributes nothing. Uses the same strict parser as the
    gate, so a malformed check value contributes nothing either."""
    sources: set[str] = set()
    for check, status in _report_statuses(safety.checks).items():
        if status is None or status in ("UNKNOWN", "ERROR"):
            continue
        sources |= CHECK_SOURCES.get(check, set())
    return sources


def checker_step(safety: SafetyReport, scout: ScoutReport,
                 token_address: str, chain: str, wallet: str,
                 snapshot: dict | None) -> tuple[bool, str, dict]:
    """Second-agent verification pass. Re-runs both screens fresh and
    requires the verdicts to agree with the first pass; requires
    Safety's verdict to rest on >= 2 independent data sources.
    Returns (ok, reason, detail)."""
    detail: dict = {"recheck": {}, "sources": sorted(corroborating_sources(safety))}
    try:
        safety2 = screen_token(token_address, chain)
        detail["recheck"]["safety"] = safety2.verdict
    except Exception as exc:
        return False, (f"Checker: Safety re-screen failed ({exc}) — "
                       "cannot verify the token verdict, trade blocked."), detail
    try:
        scout2 = screen_wallet(wallet, snapshot=snapshot)
        detail["recheck"]["scout"] = scout2.verdict
    except Exception as exc:
        return False, (f"Checker: Scout re-screen failed ({exc}) — "
                       "cannot verify the wallet verdict, trade blocked."), detail

    if safety2.verdict != safety.verdict:
        return False, (f"Checker DISAGREEMENT on the token: first screen said "
                       f"{safety.verdict}, re-screen said {safety2.verdict}. "
                       "Agents disagree — trade blocked."), detail
    if scout2.verdict != scout.verdict:
        return False, (f"Checker DISAGREEMENT on the wallet: first screen said "
                       f"{scout.verdict}, re-screen said {scout2.verdict}. "
                       "Agents disagree — trade blocked."), detail

    sources = corroborating_sources(safety)
    if len(sources) < 2:
        return False, (f"Checker: Safety's {safety.verdict} verdict rests on "
                       f"only {len(sources)} independent source(s) "
                       f"({', '.join(sorted(sources)) or 'none'}) — "
                       "not corroborated, trade blocked."), detail
    detail["sources"] = sorted(sources)
    return True, (f"Checker: both re-screens agree "
                  f"(Safety {safety2.verdict}, Scout {scout2.verdict}); "
                  f"verdict corroborated by {len(sources)} independent "
                  f"sources: {', '.join(sorted(sources))}."), detail


def _log_event(event: dict) -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    day = datetime.now(ET).strftime("%Y-%m-%d")
    event = {"ts": datetime.now(ET).isoformat(timespec="seconds"), **event}
    with open(RUNS_DIR / f"{day}.jsonl", "a") as f:
        f.write(json.dumps(event) + "\n")


def format_card(result: dict) -> str:
    """The one plain-language card the user sees for every request."""
    safety: SafetyReport = result["safety"]
    scout: ScoutReport = result["scout"]
    lines = [
        "=" * 64,
        "TRIDENT — decision card",
        "=" * 64,
        f"Token:  {safety.token} on {safety.chain}",
        f"  Safety verdict: {safety.verdict}",
    ]
    for reason in safety.reasons[:3]:
        lines.append(f"    - {reason}")
    lines += [
        f"Wallet: {scout.wallet}",
        f"  Scout verdict: {scout.verdict} (study-only — PASS means worth "
        "studying, never copy this wallet)",
    ]
    for reason in scout.reasons[:3]:
        lines.append(f"    - {reason}")
    lines.append(f"Checker: {result['checker_reason']}")
    if result.get("caution"):
        lines.append(f"CAUTION: {result['caution']}")
    lines.append(f"Decision: {result['decision']}")
    lines.append(f"Why: {result['decision_reason']}")
    execution = result.get("execution")
    if execution is not None and execution.executed:
        lines += [
            f"Executed (PAPER — no real funds): "
            f"${execution.executed_amount_usd:,.2f} -> "
            f"{execution.amount_out} tokens at "
            f"${execution.price:,.4f} per token",
            f"  Pool {execution.pool}, fee {execution.fee_tier / 1_000_000:.2%}, "
            f"quote source: {execution.quote_source}",
            f"  Slippage observed: {execution.slippage_pct}% "
            f"(cap {execution.guardrails.get('slippage_cap_pct')}%)",
            f"  Leg {execution.leg}/{execution.legs_total} — "
            f"{execution.legs_remaining} legs remaining; "
            f"daily total now "
            f"${execution.guardrails.get('daily_total_after_usd', 0):,.2f}",
            f"  Record: {execution.record_path}",
        ]
    elif execution is not None:
        lines.append(f"Executor: did not execute — {execution.reason}")
        if execution.record_path:
            lines.append(f"  Record: {execution.record_path}")
    lines.append("=" * 64)
    return "\n".join(lines)


def run_request(token_address: str, chain: str, wallet: str, plan: TradePlan,
                snapshot: dict | None = None,
                paper_mode: bool = True) -> dict:
    """Full gated flow: screen -> checker -> gate -> execute-or-block.
    Returns a dict with the reports, the decision, the execution
    result (or None when blocked before the Executor), and the card."""
    _log_event({"type": "request", "token": token_address, "chain": chain,
                "wallet": wallet, "plan": asdict(plan)})

    # 1. Safety screens the token (live). A screening failure fails CLOSED.
    try:
        safety = screen_token(token_address, chain)
    except Exception as exc:
        result = {"safety": None, "scout": None, "checker_reason":
                  "Checker did not run — Safety screen failed.",
                  "decision": "BLOCKED",
                  "decision_reason": f"Safety screen failed ({exc}) — "
                  "no verdict without evidence, trade blocked.",
                  "execution": None}
        _log_event({"type": "blocked", "reason": result["decision_reason"]})
        result["card"] = (
            "=" * 64 + "\nTRIDENT — decision card\n" + "=" * 64 +
            f"\nToken: {token_address} on {chain}\n"
            f"Decision: BLOCKED\nWhy: {result['decision_reason']}\n" + "=" * 64)
        return result
    _log_event({"type": "safety_verdict", "token": token_address,
                "chain": chain, "verdict": safety.verdict,
                "reasons": safety.reasons})

    # 2. Scout screens the wallet (live, or the dated snapshot in demo mode).
    try:
        scout = screen_wallet(wallet, snapshot=snapshot)
    except Exception as exc:
        result = {"safety": safety, "scout": None, "checker_reason":
                  "Checker did not run — Scout screen failed.",
                  "decision": "BLOCKED",
                  "decision_reason": f"Scout screen failed ({exc}) — "
                  "no verdict without evidence, trade blocked.",
                  "execution": None}
        _log_event({"type": "blocked", "reason": result["decision_reason"]})
        result["card"] = format_card({**result, "scout": ScoutReport(
            wallet=wallet, verdict="?", reasons=[result["decision_reason"]],
            checks={})})
        return result
    _log_event({"type": "scout_verdict", "wallet": wallet,
                "verdict": scout.verdict, "reasons": scout.reasons})

    # 3. Checker step: second-agent verification (Gensyn AXL story).
    checker_ok, checker_reason, checker_detail = checker_step(
        safety, scout, token_address, chain, wallet, snapshot)
    _log_event({"type": "checker", "ok": checker_ok, "reason": checker_reason,
                "detail": checker_detail})
    if not checker_ok:
        result = {"safety": safety, "scout": scout,
                  "checker_reason": checker_reason,
                  "decision": "BLOCKED", "decision_reason": checker_reason,
                  "execution": None}
        _log_event({"type": "blocked", "reason": checker_reason})
        result["card"] = format_card(result)
        return result

    # 4. The gate. Only a complete SAFE + complete PASS approves;
    # WATCH is held for review (DOT review, Dec 6, 2026).
    approved, gate_reason = decide(safety, scout)
    caution = None
    exec_plan = plan
    _log_event({"type": "gate", "approved": approved, "reason": gate_reason,
                "caution": caution})
    if not approved:
        result = {"safety": safety, "scout": scout,
                  "checker_reason": checker_reason,
                  "decision": "BLOCKED", "decision_reason": gate_reason,
                  "execution": None}
        _log_event({"type": "blocked", "reason": gate_reason})
        result["card"] = format_card(result)
        return result

    # 5. Executor runs (paper only). A guardrail abort is a BLOCK.
    execution = execute(exec_plan, paper_mode=paper_mode)
    _log_event({"type": "execution", "executed": execution.executed,
                "reason": execution.reason,
                "record": execution.record_path})
    if not execution.executed:
        result = {"safety": safety, "scout": scout,
                  "checker_reason": checker_reason, "caution": caution,
                  "decision": "BLOCKED",
                  "decision_reason": f"Gate approved, but the Executor "
                  f"aborted: {execution.reason}",
                  "execution": execution}
        result["card"] = format_card(result)
        return result

    result = {"safety": safety, "scout": scout,
              "checker_reason": checker_reason, "caution": caution,
              "decision": "EXECUTED (PAPER)",
              "decision_reason": gate_reason
              + (" " + caution if caution else ""),
              "execution": execution}
    result["card"] = format_card(result)
    return result


def run_demo(watch: bool = False) -> int:
    """The end-to-end demo: a good trade executes on paper, then the
    AVOID token is blocked on camera. With --demo-watch, a WATCH token
    is also shown held for review (blocked, not approved)."""
    snapshot = json.loads(DEMO_SNAPSHOT.read_text())
    print("TRIDENT — gated trade demo (PAPER MODE — no real funds)")
    print("A trade only happens after two independent agents sign off.")
    print()

    # Case 1 — the good trade: WETH on Base, PASS wallet (HISTORICAL snapshot).
    print("-" * 64)
    print("CASE 1 — good trade: buy $10 of WETH on Base (DCA, daily x 7)")
    print("Wallet: CccSh2xw — HISTORICAL SNAPSHOT as of 2026-11-19, "
          "not live data (the wallet fails live today; re-check live "
          "before the Dec 6 video).")
    print("-" * 64)
    plan = TradePlan(token=WETH_BASE, chain="base", amount_usd=10.0,
                     schedule="daily x 7")
    result = run_request(WETH_BASE, "base", DEMO_WALLET, plan,
                         snapshot=snapshot, paper_mode=True)
    print(result["card"])
    print()

    if watch:
        # Case 1b — WATCH token: USDC on Ethereum, bought with WETH.
        print("-" * 64)
        print("CASE 1b — WATCH trade: buy $10 of USDC on Ethereum, paid in WETH")
        print("USDC is WATCH (mint/pause/blacklist behind a single key) — "
              "the gate HOLDS it for review instead of approving it "
              "(changed Dec 6, 2026, on the DOT review).")
        print("-" * 64)
        plan_w = TradePlan(token=USDC_ETH, chain="ethereum", amount_usd=10.0,
                           schedule="daily x 7", pay_token=WETH_ETH)
        result_w = run_request(USDC_ETH, "ethereum", DEMO_WALLET, plan_w,
                               snapshot=snapshot, paper_mode=True)
        print(result_w["card"])
        print()

    # Case 2 — the counter-case: CRD is AVOID, the trade is blocked.
    print("-" * 64)
    print("CASE 2 — blocked trade: buy $10 of CRD on Ethereum")
    print("CRD screened AVOID on Dec 3 (2 holders, uncapped single-key mint, "
          "honeypot flags) — re-screened live now. (Note: its source has "
          "since been verified on Sourcify; the AVOID now rests on the "
          "other three FAILs.)")
    print("-" * 64)
    plan2 = TradePlan(token=CRD_ETH, chain="ethereum", amount_usd=10.0,
                      schedule="daily x 7")
    result2 = run_request(CRD_ETH, "ethereum", DEMO_WALLET, plan2,
                          snapshot=snapshot, paper_mode=True)
    print(result2["card"])
    print()
    if watch:
        print("Demo done: one paper trade executed, two trades blocked "
              "(AVOID token + WATCH token held for review).")
    else:
        print("Demo done: one paper trade executed, one bad trade blocked.")
    print("Logs: agents/orchestrator/runs/  |  "
          "Execution records: agents/executor/executions/")
    return 0


if __name__ == "__main__":
    print("Orchestrator — use: python -m agents.orchestrator --demo")
