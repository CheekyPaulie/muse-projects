"""Executor Agent (Uniswap DCA) — built Dec 5, 2026 (ETHGlobal Agentic Markets).

Takes an approved trade plan from the Orchestrator and executes ONE
DCA leg of it. PAPER MODE ONLY in this build: the swap is simulated
at a live quoted price and recorded — no transaction is ever sent, no
wallet or private key exists anywhere in this code. Live execution is
out of scope: ``paper_mode=False`` is refused outright.

Price source (real, live, no invented figures):
  1. Uniswap Labs Trading API quote endpoint — tried FIRST, but only
     when UNISWAP_API_KEY is set in the environment. (No key is set
     for the demo, so this path is not exercised; see FEEDBACK.md.)
  2. On-chain Uniswap V3 QuoterV2 (``quoteExactInputSingle``) over
     the shared RPC failover in ``agents.common``. This is the working
     path. Contract addresses are the canonical Uniswap V3 deployments
     (developers.uniswap.org) and are verified live with ``eth_getCode``
     before use — a wrong address fails loudly instead of quoting
     against nothing. NOTE: Base uses DIFFERENT factory/quoter
     addresses from Ethereum; both are listed below.
  3. Liquidity (USD) comes from DexScreener pairs for the token,
     corroborating the on-chain pool. A leg that is >5% of the token's
     Uniswap USD liquidity is aborted.

Guardrails (non-negotiable, see SPEC.md):
  - Max trade size per swap (default $100, EXECUTOR_MAX_TRADE_USD).
  - Slippage cap (default 1%, EXECUTOR_SLIPPAGE_PCT): the price is
    re-quoted at execution time; if it moved past the cap, abort.
  - Daily cap (default $500, EXECUTOR_DAILY_CAP_USD), tracked in a
    JSON ledger keyed by America/New_York date.
  - Kill switch: TRIDENT_KILL_SWITCH=1 in the environment, or a file
    ``agents/executor/KILL_SWITCH`` present, stops everything at once.

Only acts on a plan the Orchestrator approved. It never invents a
trade, never screens a token (that is Safety's job), never reads a
wallet (that is Scout's job).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from web3 import Web3

from agents.common import chain_config, get_web3, http_get_json

ET = ZoneInfo("America/New_York")
HERE = Path(__file__).parent
LEDGER_PATH = HERE / "daily_ledger.json"
EXECUTIONS_DIR = HERE / "executions"
KILL_SWITCH_FILE = HERE / "KILL_SWITCH"

# Canonical Uniswap V3 deployments (developers.uniswap.org, "Deployments").
# Verified live with eth_getCode during the Dec 5 build — see FEEDBACK.md.
# Base is a LATER deployment: it does NOT share Ethereum's addresses.
UNISWAP_V3 = {
    "ethereum": {
        "factory": "0x1F98431c8aD98523631AE4a59f267346ea31F984",
        "quoter_v2": "0x61fFE014bA17989E743c5F6cB21bF9697530B21e",
    },
    "base": {
        "factory": "0x33128a8fC17869897dcE68Ed026d694621f6FDfD",
        "quoter_v2": "0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a",
    },
}

# Pay token per chain when a plan does not name one: the DCA buys the
# plan token with the chain's USDC (the "dollars" in dollar-cost-average).
USDC = {
    "ethereum": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    "base": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
}

WETH = {
    "ethereum": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    "base": "0x4200000000000000000000000000000000000006",
}

FEE_TIERS = (500, 3000, 10000)  # tried in order; deepest pool wins
MAX_LIQUIDITY_SHARE = 0.05  # abort if one leg is >5% of Uniswap USD liquidity

FACTORY_ABI = [
    {"name": "getPool", "outputs": [{"type": "address"}], "inputs": [
        {"name": "tokenA", "type": "address"},
        {"name": "tokenB", "type": "address"},
        {"name": "fee", "type": "uint24"}], "stateMutability": "view", "type": "function"},
]
QUOTER_V2_ABI = [
    {"name": "quoteExactInputSingle", "outputs": [
        {"type": "uint256", "name": "amountOut"},
        {"type": "uint160", "name": "sqrtPriceX96After"},
        {"type": "uint32", "name": "initializedTicksCrossed"},
        {"type": "uint256", "name": "gasEstimate"}], "inputs": [
        {"components": [
            {"name": "tokenIn", "type": "address"},
            {"name": "tokenOut", "type": "address"},
            {"name": "amountIn", "type": "uint256"},
            {"name": "fee", "type": "uint24"},
            {"name": "sqrtPriceLimitX96", "type": "uint160"}],
         "name": "params", "type": "tuple"}],
     "stateMutability": "nonpayable", "type": "function"},
]
POOL_ABI = [
    {"name": "liquidity", "outputs": [{"type": "uint128"}],
     "inputs": [], "stateMutability": "view", "type": "function"},
]
ERC20_ABI = [
    {"name": "decimals", "outputs": [{"type": "uint8"}],
     "inputs": [], "stateMutability": "view", "type": "function"},
    {"name": "symbol", "outputs": [{"type": "string"}],
     "inputs": [], "stateMutability": "view", "type": "function"},
]


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def max_trade_usd() -> float:
    return _env_float("EXECUTOR_MAX_TRADE_USD", 100.0)


def slippage_cap_pct() -> float:
    return _env_float("EXECUTOR_SLIPPAGE_PCT", 1.0)


def daily_cap_usd() -> float:
    return _env_float("EXECUTOR_DAILY_CAP_USD", 500.0)


def kill_switch_on() -> bool:
    """One command stops everything: env var or a KILL_SWITCH file."""
    return os.environ.get("TRIDENT_KILL_SWITCH") == "1" or KILL_SWITCH_FILE.exists()


def parse_schedule(schedule: str) -> tuple[int, str]:
    """'daily x 7' -> (7, 'daily'); anything unparseable -> (1, schedule)."""
    parts = (schedule or "").lower().replace("×", "x").split("x")
    try:
        legs = int(parts[-1].strip())
        freq = parts[0].strip() or "once"
        return max(legs, 1), freq
    except (ValueError, IndexError):
        return 1, schedule or "once"


@dataclass
class TradePlan:
    token: str
    chain: str
    amount_usd: float
    schedule: str  # e.g. "daily x 7"
    pay_token: str | None = None  # default: chain USDC; WETH for the WATCH demo leg

    @property
    def legs_total(self) -> int:
        return parse_schedule(self.schedule)[0]

    @property
    def pay_token_address(self) -> str:
        if self.pay_token:
            return self.pay_token
        return USDC[self.chain.lower()]


@dataclass
class Quote:
    """One live price quote. ``price_usd`` is USD per 1 unit of the token out."""
    token: str
    pay_token: str
    chain: str
    amount_in_usd: float
    amount_out: float  # human units of the token out
    price_usd: float  # USD per 1 token out
    pool: str
    fee_tier: int
    pool_liquidity_raw: int
    liquidity_usd: float | None  # DexScreener Uniswap USD liquidity (None if unknown)
    source: str  # "uniswap-labs-api" | "uniswap-v3-quoter-v2"
    block_number: int
    quoted_at: str  # ISO timestamp, ET


@dataclass
class ExecutionResult:
    executed: bool
    reason: str
    price: float | None = None
    # --- extended record (all None when nothing executed) ---
    mode: str = "PAPER"
    token: str = ""
    chain: str = ""
    leg: int = 1
    legs_total: int = 1
    legs_remaining: int = 0
    requested_amount_usd: float | None = None
    executed_amount_usd: float | None = None
    amount_out: float | None = None
    pool: str | None = None
    fee_tier: int | None = None
    quote_source: str | None = None
    slippage_pct: float | None = None
    liquidity_usd: float | None = None
    guardrails: dict = field(default_factory=dict)
    record_path: str | None = None
    executed_at: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ quotes

def _token_decimals(w3, address: str) -> int:
    try:
        c = w3.eth.contract(address=Web3.to_checksum_address(address), abi=ERC20_ABI)
        return int(c.functions.decimals().call())
    except Exception:
        return 18


def _labs_api_quote(plan: TradePlan, amount_in_usd: float) -> Quote | None:
    """Uniswap Labs Trading API (api.uniswap.org/v2/quote). Only tried
    when UNISWAP_API_KEY is set. Best-effort: any failure returns None
    and the caller falls back to the on-chain QuoterV2. Never raises."""
    api_key = os.environ.get("UNISWAP_API_KEY")
    if not api_key:
        return None
    import requests

    chain_id = chain_config(plan.chain)["chain_id"]
    w3 = get_web3(plan.chain)
    pay_decimals = _token_decimals(w3, plan.pay_token_address)
    if plan.pay_token_address.lower() == USDC[plan.chain.lower()].lower():
        amount_in_raw = int(round(amount_in_usd * (10 ** pay_decimals)))
    else:
        # Pay token is not a dollar stablecoin: convert USD -> pay-token
        # units at its live USD price first (same rule as the quoter path).
        pay_price_usd = _usd_price_of_token(
            w3, plan.chain.lower(), plan.pay_token_address, USDC[plan.chain.lower()])
        amount_in_raw = int(round(amount_in_usd / pay_price_usd * (10 ** pay_decimals)))
    try:
        resp = requests.post(
            "https://api.uniswap.org/v2/quote",
            json={
                "tokenInChainId": chain_id,
                "tokenOutChainId": chain_id,
                "tokenIn": plan.pay_token_address,
                "tokenOut": plan.token,
                "amount": str(amount_in_raw),
                "type": "EXACT_INPUT",
            },
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            timeout=20,
        )
        if resp.status_code != 200:
            return None
        body = resp.json()
        q = body.get("quote") or {}
        amount_out_raw = int(q.get("amountOut") or q.get("amount") or 0)
        if not amount_out_raw:
            return None
        token_decimals = _token_decimals(w3, plan.token)
        amount_out = amount_out_raw / (10 ** token_decimals)
        return Quote(
            token=plan.token, pay_token=plan.pay_token_address,
            chain=plan.chain, amount_in_usd=amount_in_usd,
            amount_out=amount_out,
            price_usd=amount_in_usd / amount_out if amount_out else 0.0,
            pool=q.get("poolAddress") or "",
            fee_tier=int(q.get("fee") or 0),
            pool_liquidity_raw=0,
            liquidity_usd=_dexscreener_liquidity_usd(plan.token),
            source="uniswap-labs-api",
            block_number=int(body.get("blockNumber") or 0),
            quoted_at=datetime.now(ET).isoformat(timespec="seconds"),
        )
    except Exception:
        return None


def _dexscreener_liquidity_usd(token: str) -> float | None:
    """Total Uniswap USD liquidity for a token across DexScreener pairs.
    Returns None when DexScreener is unreachable (caller decides how
    to treat unknown liquidity). DexScreener caps at 30 pairs, so this
    is a lower bound for widely-paired tokens."""
    data, err = http_get_json(
        f"https://api.dexscreener.com/latest/dex/tokens/{token}")
    if err or not data:
        return None
    total = 0.0
    for pair in data.get("pairs") or []:
        if (pair.get("dexId") or "").lower() == "uniswap":
            total += float((pair.get("liquidity") or {}).get("usd") or 0)
    return total


def _usd_price_of_token(w3, chain: str, token: str, stablecoin: str) -> float:
    """USD price of one whole unit of ``token``: quote 1 unit of the
    token -> the chain's USDC through the deepest V3 pool. Only used
    when the pay token is NOT itself a dollar stablecoin (e.g. paying
    in WETH) — the leg amount is in USD, so it must be converted into
    pay-token units at the live price first."""
    addrs = UNISWAP_V3[chain]
    factory = w3.eth.contract(
        address=Web3.to_checksum_address(addrs["factory"]), abi=FACTORY_ABI)
    quoter = w3.eth.contract(
        address=Web3.to_checksum_address(addrs["quoter_v2"]), abi=QUOTER_V2_ABI)
    token = Web3.to_checksum_address(token)
    stable = Web3.to_checksum_address(stablecoin)
    decimals = _token_decimals(w3, token)
    best = None
    for fee in FEE_TIERS:
        pool = factory.functions.getPool(token, stable, fee).call()
        if pool == "0x0000000000000000000000000000000000000000":
            continue
        try:
            liq = int(w3.eth.contract(address=pool, abi=POOL_ABI)
                      .functions.liquidity().call())
            out = quoter.functions.quoteExactInputSingle(
                (token, stable, 10 ** decimals, fee, 0)).call()
        except Exception:
            continue
        if best is None or liq > best[0]:
            best = (liq, int(out[0]))
    if best is None:
        raise RuntimeError(f"No Uniswap V3 pool prices {token} in USD on {chain}")
    stable_decimals = _token_decimals(w3, stable)
    return best[1] / (10 ** stable_decimals)


def quote_price(plan: TradePlan, amount_in_usd: float) -> Quote:
    """Live price for one leg: Labs API first (if keyed), else on-chain
    Uniswap V3 QuoterV2. Picks the fee tier whose pool has the deepest
    on-chain liquidity. Raises RuntimeError if no pool quotes."""
    labs = _labs_api_quote(plan, amount_in_usd)
    if labs is not None:
        return labs

    chain = plan.chain.lower()
    if chain not in UNISWAP_V3:
        raise RuntimeError(f"Unsupported chain {plan.chain!r} for Executor")
    w3 = get_web3(chain)
    addrs = UNISWAP_V3[chain]
    quoter_addr = Web3.to_checksum_address(addrs["quoter_v2"])
    factory_addr = Web3.to_checksum_address(addrs["factory"])
    # Fail loudly on a wrong/missing deployment instead of quoting air.
    if len(w3.eth.get_code(quoter_addr)) <= 2:
        raise RuntimeError(f"No QuoterV2 code at {quoter_addr} on {chain}")
    if len(w3.eth.get_code(factory_addr)) <= 2:
        raise RuntimeError(f"No V3 factory code at {factory_addr} on {chain}")

    token = Web3.to_checksum_address(plan.token)
    pay = Web3.to_checksum_address(plan.pay_token_address)
    pay_decimals = _token_decimals(w3, pay)
    token_decimals = _token_decimals(w3, token)
    # The leg amount is USD. If the pay token is a dollar stablecoin,
    # $N is N pay-token units; otherwise convert USD -> pay-token units
    # at the pay token's live USD price first.
    if pay.lower() == USDC[chain].lower():
        amount_in_raw = int(round(amount_in_usd * (10 ** pay_decimals)))
    else:
        pay_price_usd = _usd_price_of_token(w3, chain, pay, USDC[chain])
        amount_in_raw = int(round(amount_in_usd / pay_price_usd * (10 ** pay_decimals)))

    factory = w3.eth.contract(address=factory_addr, abi=FACTORY_ABI)
    quoter = w3.eth.contract(address=quoter_addr, abi=QUOTER_V2_ABI)
    block = w3.eth.block_number

    best = None  # (pool_liquidity, pool, fee, amount_out)
    errors = []
    for fee in FEE_TIERS:
        try:
            pool = factory.functions.getPool(pay, token, fee).call()
        except Exception as exc:
            errors.append(f"fee {fee}: getPool failed ({exc})")
            continue
        if pool == "0x0000000000000000000000000000000000000000":
            continue
        try:
            pool_c = w3.eth.contract(address=pool, abi=POOL_ABI)
            liq = int(pool_c.functions.liquidity().call())
            out = quoter.functions.quoteExactInputSingle(
                (pay, token, amount_in_raw, fee, 0)).call()
        except Exception as exc:
            errors.append(f"fee {fee}: quote failed ({type(exc).__name__})")
            continue
        if best is None or liq > best[0]:
            best = (liq, pool, fee, int(out[0]))
    if best is None:
        raise RuntimeError(
            f"No Uniswap V3 pool quotes {plan.pay_token_address} -> "
            f"{plan.token} on {chain} at any fee tier. " + "; ".join(errors))

    liq_raw, pool, fee, amount_out_raw = best
    amount_out = amount_out_raw / (10 ** token_decimals)
    return Quote(
        token=plan.token, pay_token=plan.pay_token_address,
        chain=plan.chain, amount_in_usd=amount_in_usd,
        amount_out=amount_out,
        price_usd=amount_in_usd / amount_out if amount_out else 0.0,
        pool=pool, fee_tier=fee, pool_liquidity_raw=liq_raw,
        liquidity_usd=_dexscreener_liquidity_usd(plan.token),
        source="uniswap-v3-quoter-v2",
        block_number=block,
        quoted_at=datetime.now(ET).isoformat(timespec="seconds"),
    )


# -------------------------------------------------------------- daily ledger

def _load_ledger(path: Path = LEDGER_PATH) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _save_ledger(ledger: dict, path: Path = LEDGER_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=2))


def daily_total_usd(path: Path = LEDGER_PATH,
                    today: str | None = None) -> float:
    today = today or datetime.now(ET).strftime("%Y-%m-%d")
    return float(_load_ledger(path).get(today, {}).get("total_usd", 0.0))


def _record_leg_in_ledger(amount_usd: float, path: Path = LEDGER_PATH,
                         today: str | None = None) -> float:
    today = today or datetime.now(ET).strftime("%Y-%m-%d")
    ledger = _load_ledger(path)
    day = ledger.setdefault(today, {"total_usd": 0.0, "legs": 0})
    day["total_usd"] = round(float(day["total_usd"]) + amount_usd, 2)
    day["legs"] = int(day.get("legs", 0)) + 1
    _save_ledger(ledger, path)
    return day["total_usd"]


# ------------------------------------------------------------------ execute

def _abort(reason: str, plan: TradePlan, guardrails: dict,
           quote: Quote | None = None, leg: int = 1) -> ExecutionResult:
    """A leg that did not execute is still recorded: what was skipped
    and why is part of the execution record (SPEC flow step 5)."""
    result = ExecutionResult(
        executed=False, reason=reason, mode="PAPER",
        token=plan.token, chain=plan.chain, leg=leg,
        legs_total=plan.legs_total,
        legs_remaining=plan.legs_total - leg,
        requested_amount_usd=plan.amount_usd,
        executed_amount_usd=None,
        pool=quote.pool if quote else None,
        fee_tier=quote.fee_tier if quote else None,
        quote_source=quote.source if quote else None,
        liquidity_usd=quote.liquidity_usd if quote else None,
        guardrails=guardrails,
        executed_at=datetime.now(ET).isoformat(timespec="seconds"),
    )
    EXECUTIONS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(ET).strftime("%Y%m%d-%H%M%S")
    path = EXECUTIONS_DIR / f"{stamp}_{plan.token[:10]}_leg{leg}_ABORTED.json"
    path.write_text(json.dumps(result.to_dict(), indent=2))
    result.record_path = str(path)
    return result


def execute(plan: TradePlan, paper_mode: bool = True,
            quote_fn=None, ledger_path: Path | None = None,
            leg: int = 1) -> ExecutionResult:
    """Execute one DCA leg. ``quote_fn`` is a test hook (defaults to the
    live quoter); ``ledger_path`` lets tests use a throwaway ledger.

    PAPER MODE ONLY. ``paper_mode=False`` is refused — live execution
    is not implemented in this build and no transaction is ever sent.
    """
    ledger_path = ledger_path or LEDGER_PATH
    guardrails = {
        "max_trade_usd": max_trade_usd(),
        "slippage_cap_pct": slippage_cap_pct(),
        "daily_cap_usd": daily_cap_usd(),
        "kill_switch": kill_switch_on(),
        "daily_total_before_usd": daily_total_usd(ledger_path),
    }

    if not paper_mode:
        # Live execution is out of scope for the demo build. Refuse
        # instead of silently paper-trading a "live" request.
        return _abort(
            "Refused: live execution is not implemented in this build — "
            "paper mode only. No transaction was sent.", plan, guardrails, leg=leg)

    if kill_switch_on():
        return _abort("Aborted: kill switch is ON (TRIDENT_KILL_SWITCH=1 or "
                      "agents/executor/KILL_SWITCH exists). Everything stops.",
                      plan, guardrails, leg=leg)

    if plan.amount_usd <= 0:
        return _abort(f"Aborted: leg amount ${plan.amount_usd} is not positive.",
                      plan, guardrails, leg=leg)

    if plan.amount_usd > max_trade_usd():
        return _abort(
            f"Aborted: leg ${plan.amount_usd:,.2f} exceeds the max trade size "
            f"${max_trade_usd():,.2f} per swap.", plan, guardrails, leg=leg)

    spent_today = daily_total_usd(ledger_path)
    if spent_today + plan.amount_usd > daily_cap_usd():
        return _abort(
            f"Aborted: daily cap ${daily_cap_usd():,.2f} would be exceeded "
            f"(already spent ${spent_today:,.2f} today, leg is "
            f"${plan.amount_usd:,.2f}).", plan, guardrails, leg=leg)

    quote = (quote_fn or quote_price)(plan, plan.amount_usd)
    if quote is None:
        return _abort("Aborted: no live price quote available — refusing to "
                      "execute blind.", plan, guardrails, leg=leg)

    # Slippage guard: re-quote at execution time and compare.
    exec_quote = (quote_fn or quote_price)(plan, plan.amount_usd)
    if quote.price_usd > 0:
        slippage = abs(exec_quote.price_usd - quote.price_usd) / quote.price_usd * 100
    else:
        slippage = 0.0
    guardrails["slippage_pct"] = round(slippage, 4)
    if slippage > slippage_cap_pct():
        return _abort(
            f"Aborted: price moved {slippage:.2f}% between quote and execution, "
            f"past the {slippage_cap_pct():.2f}% slippage cap "
            f"(quoted ${quote.price_usd:,.4f}, re-quoted "
            f"${exec_quote.price_usd:,.4f} per token).",
            plan, guardrails, quote=exec_quote, leg=leg)

    # Liquidity guard: one leg must not be >5% of Uniswap USD liquidity.
    # If DexScreener is unreachable, fall back to the on-chain pool
    # existing with non-zero liquidity, and say so in the record.
    if quote.liquidity_usd is not None:
        guardrails["liquidity_usd"] = quote.liquidity_usd
        if quote.liquidity_usd <= 0:
            return _abort(
                "Aborted: no Uniswap USD liquidity reported for this token — "
                "too thin to trade.", plan, guardrails, quote=exec_quote, leg=leg)
        share = plan.amount_usd / quote.liquidity_usd
        guardrails["liquidity_share"] = round(share, 6)
        if share > MAX_LIQUIDITY_SHARE:
            return _abort(
                f"Aborted: leg ${plan.amount_usd:,.2f} is {share * 100:.1f}% of "
                f"the token's Uniswap liquidity "
                f"(${quote.liquidity_usd:,.0f}) — over the "
                f"{MAX_LIQUIDITY_SHARE * 100:.0f}% cap.",
                plan, guardrails, quote=exec_quote, leg=leg)
    else:
        guardrails["liquidity_usd"] = None
        guardrails["liquidity_note"] = (
            "DexScreener unreachable — USD liquidity unknown; proceeding on "
            "on-chain pool presence only (pool exists, liquidity > 0).")
        if quote.pool_liquidity_raw <= 0:
            return _abort(
                "Aborted: on-chain pool has zero liquidity.",
                plan, guardrails, quote=exec_quote, leg=leg)

    # ---- PAPER execution: simulate the swap at the re-quoted price.
    # No transaction is built, signed, or sent. No wallet, no key.
    amount_out = exec_quote.amount_out
    new_daily_total = _record_leg_in_ledger(plan.amount_usd, ledger_path)
    guardrails["daily_total_after_usd"] = new_daily_total

    result = ExecutionResult(
        executed=True,
        reason=(f"PAPER leg {leg}/{plan.legs_total} executed at "
                f"${exec_quote.price_usd:,.4f} per token "
                f"({exec_quote.source}, block {exec_quote.block_number}). "
                f"No real funds moved."),
        price=exec_quote.price_usd,
        mode="PAPER",
        token=plan.token, chain=plan.chain, leg=leg,
        legs_total=plan.legs_total,
        legs_remaining=plan.legs_total - leg,
        requested_amount_usd=plan.amount_usd,
        executed_amount_usd=plan.amount_usd,
        amount_out=amount_out,
        pool=exec_quote.pool, fee_tier=exec_quote.fee_tier,
        quote_source=exec_quote.source,
        slippage_pct=round(slippage, 4),
        liquidity_usd=exec_quote.liquidity_usd,
        guardrails=guardrails,
        executed_at=datetime.now(ET).isoformat(timespec="seconds"),
    )
    EXECUTIONS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(ET).strftime("%Y%m%d-%H%M%S")
    path = EXECUTIONS_DIR / f"{stamp}_{plan.token[:10]}_leg{leg}.json"
    path.write_text(json.dumps(result.to_dict(), indent=2))
    result.record_path = str(path)
    return result


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="agents.executor.agent")
    parser.add_argument("--token", required=True, help="token contract address to buy")
    parser.add_argument("--chain", default="base", help="ethereum | base")
    parser.add_argument("--amount-usd", type=float, required=True)
    parser.add_argument("--schedule", default="once x 1")
    parser.add_argument("--pay-token", default=None,
                        help="token to pay with (default: chain USDC)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    plan = TradePlan(token=args.token, chain=args.chain,
                     amount_usd=args.amount_usd, schedule=args.schedule,
                     pay_token=args.pay_token)
    result = execute(plan, paper_mode=True)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(f"Mode: {result.mode} (paper — no real funds)")
        print(f"Executed: {result.executed}")
        print(f"Reason: {result.reason}")
        if result.executed:
            print(f"Price: ${result.price:,.4f} per token "
                  f"(pool {result.pool}, fee {result.fee_tier} bps, "
                  f"source {result.quote_source})")
            print(f"Received (paper): {result.amount_out} tokens for "
                  f"${result.executed_amount_usd:,.2f}")
            print(f"Leg {result.leg}/{result.legs_total}, "
                  f"{result.legs_remaining} legs remaining")
            print(f"Record: {result.record_path}")
    return 0 if result.executed else 1


if __name__ == "__main__":
    raise SystemExit(main())
