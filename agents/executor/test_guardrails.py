"""Executor guardrail tests — run with the venv python, no pytest needed:

    .venv/bin/python agents/executor/test_guardrails.py

All quotes are stubbed (deterministic); no network, no real funds.
The live-quote path is covered by the end-to-end demo instead.
Exits 0 when every guardrail behaves, 1 otherwise. Test records
written to agents/executor/executions/ are deleted on exit.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agents.executor import agent as ex  # noqa: E402
from agents.executor.agent import TradePlan, execute  # noqa: E402

FAILURES: list[str] = []
EXEC_DIR = ex.EXECUTIONS_DIR


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def make_quote(price_usd: float = 1345.0, liquidity_usd: float | None = 67_000_000.0):
    return ex.Quote(
        token="0x4200000000000000000000000000000000000006",
        pay_token="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        chain="base", amount_in_usd=10.0,
        amount_out=10.0 / price_usd, price_usd=price_usd,
        pool="0xd0b53D9277642d899DF5C87A3966A349A798F224",
        fee_tier=500, pool_liquidity_raw=142746996268318478,
        liquidity_usd=liquidity_usd, source="test-stub",
        block_number=66590743,
        quoted_at="2026-12-05T17:00:00-05:00",
    )


def plan(amount: float = 10.0) -> TradePlan:
    return TradePlan(token="0x4200000000000000000000000000000000000006",
                     chain="base", amount_usd=amount, schedule="daily x 7")


def temp_ledger() -> Path:
    d = Path(tempfile.mkdtemp(prefix="trident-ledger-"))
    return d / "ledger.json"


def main() -> int:
    before = set(p.name for p in EXEC_DIR.glob("*.json")) if EXEC_DIR.exists() else set()
    print("Executor guardrail tests (stubbed quotes, temp ledgers)")

    # 1. Happy path: $10 leg executes on paper.
    res = execute(plan(10.0), paper_mode=True,
                  quote_fn=lambda p, a: make_quote(), ledger_path=temp_ledger())
    check("happy path executes", res.executed and res.mode == "PAPER",
          f"price ${res.price:,.2f}, out {res.amount_out}, legs left {res.legs_remaining}")
    check("happy path records price + pool", res.pool is not None and res.price is not None)
    check("happy path legs_remaining = 6", res.legs_remaining == 6)

    # 2. Over the max trade size ($100 default) aborts.
    res = execute(plan(150.0), paper_mode=True,
                  quote_fn=lambda p, a: make_quote(), ledger_path=temp_ledger())
    check("over max trade size aborts", not res.executed and "max trade size" in res.reason,
          res.reason[:80])

    # 3. Kill switch (env var) aborts everything.
    os.environ["TRIDENT_KILL_SWITCH"] = "1"
    try:
        res = execute(plan(10.0), paper_mode=True,
                      quote_fn=lambda p, a: make_quote(), ledger_path=temp_ledger())
    finally:
        del os.environ["TRIDENT_KILL_SWITCH"]
    check("kill switch aborts", not res.executed and "kill switch" in res.reason.lower(),
          res.reason[:80])

    # 4. Daily cap ($500): $495 already spent + $10 leg = over.
    led = temp_ledger()
    led.parent.mkdir(parents=True, exist_ok=True)
    led.write_text(json.dumps({"2026-12-05": {"total_usd": 495.0, "legs": 49}}))
    # Force "today" to the seeded date by patching via a ledger that the
    # code reads as today is not possible; instead seed today's real date.
    from datetime import datetime
    today = datetime.now(ex.ET).strftime("%Y-%m-%d")
    led.write_text(json.dumps({today: {"total_usd": 495.0, "legs": 49}}))
    res = execute(plan(10.0), paper_mode=True,
                  quote_fn=lambda p, a: make_quote(), ledger_path=led)
    check("daily cap aborts", not res.executed and "daily cap" in res.reason,
          res.reason[:90])
    # ...and a $5 leg fits under the cap.
    res = execute(plan(5.0), paper_mode=True,
                  quote_fn=lambda p, a: make_quote(), ledger_path=led)
    check("leg under daily cap executes", res.executed,
          f"daily total after ${res.guardrails.get('daily_total_after_usd')}")

    # 5. Slippage: quote $1345, re-quote $1300 = 3.3% move > 1% cap.
    quotes = iter([make_quote(1345.0), make_quote(1300.0)])

    def moving_quote(p, a):
        return next(quotes)

    res = execute(plan(10.0), paper_mode=True, quote_fn=moving_quote,
                  ledger_path=temp_ledger())
    check("slippage breach aborts", not res.executed and "slippage" in res.reason.lower(),
          res.reason[:100])

    # 6. Live mode is refused outright.
    res = execute(plan(10.0), paper_mode=False,
                  quote_fn=lambda p, a: make_quote(), ledger_path=temp_ledger())
    check("live mode refused", not res.executed and "live execution" in res.reason.lower(),
          res.reason[:80])

    # 7. Thin liquidity: $10 leg is 10% of $100 liquidity > 5% cap.
    res = execute(plan(10.0), paper_mode=True,
                  quote_fn=lambda p, a: make_quote(liquidity_usd=100.0),
                  ledger_path=temp_ledger())
    check("thin liquidity aborts", not res.executed and "liquidity" in res.reason.lower(),
          res.reason[:100])

    # 8. Unknown liquidity (DexScreener down) + live pool: proceeds, flagged.
    res = execute(plan(10.0), paper_mode=True,
                  quote_fn=lambda p, a: make_quote(liquidity_usd=None),
                  ledger_path=temp_ledger())
    check("unknown USD liquidity proceeds on on-chain pool (flagged)",
          res.executed and "DexScreener unreachable" in
          res.guardrails.get("liquidity_note", ""))

    # Clean up test records so the executions/ dir only holds real runs.
    if EXEC_DIR.exists():
        for p in EXEC_DIR.glob("*.json"):
            if p.name not in before:
                p.unlink()

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURES: {FAILURES}")
        return 1
    print("All guardrail tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
