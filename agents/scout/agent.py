"""Scout Agent — screens a wallet address and returns a study-only
verdict: PASS / FAIL + reasons. Analysis only — it never trades, never
copies a wallet, never publishes a Callout, never touches any account.
A PASS means "worth studying", never "copy this wallet".

Built Dec 4, 2026 (ETHGlobal Agentic Markets, day 2). Read-only:
every check is a public-API lookup. No verdict without evidence —
a check that cannot run reports UNKNOWN with the reason, and UNKNOWN
blocks a PASS (a PASS requires every check to clear).

Checks (SPEC.md, in order):
  1. 30-day realized PnL ($2,500+ bar — consistency over size)
  2. win rate 55%+ over 30 days
  3. 7-day realized PnL positive
  4. tokens created — zero (a deployer is a FAIL, not a trader)
  5. wallet age 30+ days (younger goes on a watch list, not in the bin)
  6. KOL / bot tags — any bot, sandwich, arbitrage or terminal tag = FAIL
  7. trade-count sanity — over 10,000 trades in 30 days = FAIL (churn)
  8. green-day consistency — 10 green days out of the last 14

Data sources (all public, no key required for the demo):
  - GMGN OpenAPI (openapi.gmgn.ai) — wallet_stats (realized PnL,
    win rate, buy/sell counts, tags, tokens created, wallet age),
    created_tokens (corroborates the tokens-created count), and
    wallet_activity (per-trade history, used to reconstruct a dated
    green-day window for a historical fixture).
    Auth is GMGN's published public demo key, overridable with the
    GMGN_API_KEY environment variable. The demo key was already used
    for this same screening work in prior triage passes.
  - Green-day log (green_days.json next to this file) — the rolling
    14-day record, seeded from Paul's daily green-day check. Each
    live run records today's 1d realized PnL if the day is not
    already logged, so the log grows the same way the tracker does.
    Days with no entry count as not green, exactly as the tracker
    reports them (e.g. 3/14 on Dec 4, 2026 for AZLv3bQM).

Historical fixtures: no live PASS wallet existed on Dec 3, 2026
(weekly screen: 0 of 82 passed), so the PASS test case is a dated
snapshot — agents/scout/fixtures/cccsh2xw-2026-11-19.json — run
with --snapshot. The snapshot carries raw inputs only; the verdict
is computed from them by the same 8 checks. It is labelled with
its Nov 19 date wherever it appears and must be re-checked live
before the Dec 6 video.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# ------------------------------------------------------------------ bars

PNL_30D_MIN_USD = 2_500.0
WIN_RATE_MIN = 0.55
MAX_TRADES_30D = 10_000
MIN_AGE_DAYS = 30
GREEN_DAYS_MIN = 10
GREEN_DAYS_WINDOW = 14

# Substrings that mark a GMGN tag as a bot / sandwich / arbitrage /
# trading-terminal tag. Paul's weekly screen treats the terminal tags
# (axiom / gmgn / photon) as bot tags too — a wallet running through
# those terminals is running automation, not picking trades by hand.
FAIL_TAG_SUBSTRINGS = (
    "sandwich",
    "bot",
    "arbitrag",
    "kol",
    "sniper",
    "mev",
    "scam",
    "wash",
    "axiom",
    "gmgn",
    "photon",
    "bullx",
    "padre",
)

# GMGN's published public demo key, already used for this screening
# work in prior triage passes. Set GMGN_API_KEY to use a real key.
GMGN_API_KEY = os.environ.get("GMGN_API_KEY") or "gmgn_solbscbaseethmonadtron"
GMGN_BASE = "https://openapi.gmgn.ai"
GMGN_CLIENT_ID = "trident"

ET = ZoneInfo("America/New_York")
LOG_PATH = Path(__file__).parent / "green_days.json"


@dataclass
class ScoutReport:
    wallet: str
    verdict: str  # PASS | FAIL
    reasons: list[str]
    checks: dict[str, str]  # check name -> result


# ------------------------------------------------------------ data sources

def _gmgn_get(path: str, params: dict | None = None):
    """GET a GMGN OpenAPI endpoint. Returns (data, error)."""
    import requests

    q = dict(params or {})
    q["timestamp"] = str(int(time.time() * 1000))
    q["client_id"] = GMGN_CLIENT_ID
    try:
        resp = requests.get(
            GMGN_BASE + path,
            params=q,
            headers={"X-APIKEY": GMGN_API_KEY},
            timeout=25,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"
        body = resp.json()
        if body.get("code") != 0:
            return None, body.get("message") or body.get("error") or "bad response"
        return body.get("data"), None
    except Exception as exc:  # network down, timeout, bad JSON — never crash
        return None, f"{type(exc).__name__}: {exc}"


def _wallet_stats(wallet: str, period: str):
    """GMGN wallet_stats for one window (1d / 7d / 30d)."""
    return _gmgn_get(
        "/v1/user/wallet_stats",
        {"wallet_address": wallet, "chain": "sol", "period": period},
    )


def _created_tokens(wallet: str):
    """GMGN created_tokens — corroborates the tokens-created count."""
    return _gmgn_get(
        "/v1/user/created_tokens",
        {"wallet_address": wallet, "chain": "sol"},
    )


def _wallet_activity(wallet: str, max_pages: int = 400):
    """Page GMGN wallet_activity newest-first, deduped by tx hash.

    The feed repeats the same trade once per route it took (a single
    sell can appear 30 times), so summing raw rows overcounts wildly
    — dedupe on tx_hash before doing any arithmetic. Returns a list
    of unique activities, newest first. Stops after max_pages.
    """
    seen: set[str] = set()
    out: list[dict] = []
    cursor = None
    for _ in range(max_pages):
        params = {"wallet_address": wallet, "chain": "sol"}
        if cursor:
            params["cursor"] = cursor
        data, err = _gmgn_get("/v1/user/wallet_activity", params)
        if data is None:
            break
        acts = data.get("activities") or []
        if not acts:
            break
        for act in acts:
            tx = act.get("tx_hash")
            if tx and tx in seen:
                continue
            if tx:
                seen.add(tx)
            out.append(act)
        cursor = data.get("next")
        if not cursor:
            break
    return out


def daily_realized_pnl(wallet: str, days: int = 14, as_of: datetime | None = None,
                       max_pages: int = 400):
    """Realized PnL per calendar day (ET) over the last `days` days,
    reconstructed from wallet_activity closes.

    For each sell, realized PnL is proceeds minus cost basis
    (cost_usd - buy_cost_usd). Sells with no cost basis on file are
    skipped and counted, never treated as zero-cost (that would
    invent losses). Returns (daily dict, skipped_no_basis, pages_note).
    """
    now = as_of or datetime.now(ET)
    cutoff = int((now - timedelta(days=days)).timestamp())
    daily: dict[str, float] = {}
    skipped = 0
    acts = _wallet_activity(wallet, max_pages=max_pages)
    covered = False
    for act in acts:
        ts = act.get("timestamp") or 0
        if ts > int(now.timestamp()):
            continue  # after as_of — not part of this window
        if ts < cutoff:
            covered = True
            break
        if act.get("event_type") != "sell":
            continue
        cost = act.get("cost_usd")
        basis = act.get("buy_cost_usd")
        if cost is None or basis is None:
            skipped += 1
            continue
        day = datetime.fromtimestamp(ts, ET).strftime("%Y-%m-%d")
        daily[day] = daily.get(day, 0.0) + float(cost) - float(basis)
    note = ""
    if not covered:
        note = f"activity paging stopped after {max_pages} pages before covering {days} days"
    return daily, skipped, note


# ------------------------------------------------------- green-day log

def _load_log(path: Path = LOG_PATH) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {"wallets": {}}


def _save_log(log: dict, path: Path = LOG_PATH) -> None:
    path.write_text(json.dumps(log, indent=2, sort_keys=True) + "\n")


def record_today(wallet: str, path: Path = LOG_PATH) -> str | None:
    """Record today's 1d realized PnL for the wallet if the day is
    not already logged. Returns a note about what was recorded, or
    None when nothing was added. Local bookkeeping only — no account
    is touched."""
    log = _load_log(path)
    today = datetime.now(ET).strftime("%Y-%m-%d")
    entries = log.setdefault("wallets", {}).setdefault(wallet, {})
    if today in entries:
        return None
    data, err = _wallet_stats(wallet, "1d")
    if data is None:
        return f"could not record today ({today}): GMGN 1d lookup failed ({err})"
    try:
        pnl = float(data.get("realized_profit") or 0)
    except (TypeError, ValueError):
        return f"could not record today ({today}): bad 1d figure from GMGN"
    entries[today] = round(pnl, 2)
    _save_log(log, path)
    return f"recorded {today}: 1d realized PnL ${pnl:,.2f}"


def green_days(wallet: str, path: Path = LOG_PATH,
               days: int = GREEN_DAYS_WINDOW):
    """Green days out of the last `days` calendar days (ET) from the
    log. Days with no entry count as not green — the same rule Paul's
    daily tracker uses. Returns (green, days_logged, window_start)."""
    log = _load_log(path)
    entries = (log.get("wallets") or {}).get(wallet) or {}
    today = datetime.now(ET).date()
    green = 0
    logged = 0
    for i in range(days):
        day = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        if day in entries:
            logged += 1
            if entries[day] > 0:
                green += 1
    start = (today - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    return green, logged, start


# ------------------------------------------------------------------ checks

def _f(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _check_pnl_30d(stats30):
    if stats30 is None:
        return "UNKNOWN", "30d realized PnL unavailable (GMGN unreachable)"
    pnl = _f(stats30.get("realized_profit"))
    if pnl is None:
        return "UNKNOWN", "30d realized PnL missing from GMGN response"
    if pnl >= PNL_30D_MIN_USD:
        return "PASS", f"30d realized PnL ${pnl:,.2f} (bar is ${PNL_30D_MIN_USD:,.0f}+)"
    return "FAIL", f"30d realized PnL ${pnl:,.2f} — below the ${PNL_30D_MIN_USD:,.0f} bar"


def _check_win_rate(stats30):
    if stats30 is None:
        return "UNKNOWN", "30d win rate unavailable (GMGN unreachable)"
    wr = _f((stats30.get("pnl_stat") or {}).get("winrate"))
    if wr is None:
        return "UNKNOWN", "30d win rate missing from GMGN response"
    if wr >= WIN_RATE_MIN:
        return "PASS", f"30d win rate {wr * 100:.1f}% (bar is {WIN_RATE_MIN * 100:.0f}%+)"
    return "FAIL", f"30d win rate {wr * 100:.1f}% — below the {WIN_RATE_MIN * 100:.0f}% bar"


def _check_pnl_7d(stats7):
    if stats7 is None:
        return "UNKNOWN", "7d realized PnL unavailable (GMGN unreachable)"
    pnl = _f(stats7.get("realized_profit"))
    if pnl is None:
        return "UNKNOWN", "7d realized PnL missing from GMGN response"
    wr7 = _f((stats7.get("pnl_stat") or {}).get("winrate"))
    wr_txt = f" (7d win rate {wr7 * 100:.1f}%)" if wr7 is not None else ""
    if pnl > 0:
        strength = "barely positive" if pnl < 100 else "recent form agrees with the 30d window"
        return "PASS", f"7d realized PnL ${pnl:,.2f}{wr_txt} — {strength}"
    if pnl == 0:
        return "FAIL", f"7d realized PnL $0{wr_txt} — no recent trading, the 30d run is stale"
    return "FAIL", f"7d realized PnL ${pnl:,.2f}{wr_txt} — recent form is red"


def _check_tokens_created(stats30, created):
    counts = []
    if stats30 is not None:
        n = _f((stats30.get("common") or {}).get("created_token_count"))
        if n is not None:
            counts.append(("wallet_stats", int(n)))
    if created is not None:
        try:
            n = int(created.get("inner_count") or 0) + int(created.get("open_count") or 0)
            counts.append(("created_tokens", n))
        except (TypeError, ValueError):
            pass
    if not counts:
        return "UNKNOWN", "tokens created unavailable (GMGN unreachable)"
    worst = max(counts, key=lambda kv: kv[1])
    if worst[1] == 0:
        return "PASS", "0 tokens created — a trader, not a deployer"
    detail = "; ".join(f"{src}: {n:,}" for src, n in counts)
    if len(set(n for _, n in counts)) > 1:
        detail += " (sources disagree — using the larger count)"
    return "FAIL", f"{worst[1]:,} tokens created ({detail}) — deployer, not a trader"


def _check_wallet_age(stats30):
    if stats30 is None:
        return "UNKNOWN", "wallet age unavailable (GMGN unreachable)"
    created_at = _f((stats30.get("common") or {}).get("created_at"))
    if not created_at:
        return "UNKNOWN", "wallet creation time missing from GMGN response"
    age_days = (time.time() - created_at) / 86400
    born = datetime.fromtimestamp(created_at, ET).strftime("%Y-%m-%d")
    if age_days >= MIN_AGE_DAYS:
        return "PASS", f"wallet is {age_days:.0f} days old (first seen {born}; bar is {MIN_AGE_DAYS}+ days)"
    recheck = datetime.fromtimestamp(created_at + MIN_AGE_DAYS * 86400, ET).strftime("%Y-%m-%d")
    return "FAIL", (
        f"wallet is only {age_days:.0f} days old (first seen {born}) — "
        f"too young to judge; watch until it ages in, re-check {recheck}"
    )


def _check_tags(stats30):
    if stats30 is None:
        return "UNKNOWN", "tags unavailable (GMGN unreachable)"
    common = stats30.get("common") or {}
    tags = list(common.get("tags") or [])
    if common.get("tag"):
        tags.append(common["tag"])
    bad = [t for t in tags if any(s in str(t).lower() for s in FAIL_TAG_SUBSTRINGS)]
    if bad:
        return "FAIL", f"GMGN tags: {', '.join(bad)} — bot / sandwich / arbitrage pattern, not a hand trader"
    if tags:
        return "PASS", f"GMGN tags: {', '.join(tags)} — no bot, sandwich or arbitrage tag"
    return "PASS", "no GMGN tags — no bot, sandwich or arbitrage tag"


def _check_trade_count(stats30):
    if stats30 is None:
        return "UNKNOWN", "trade count unavailable (GMGN unreachable)"
    buy = _f(stats30.get("buy")) or 0
    sell = _f(stats30.get("sell")) or 0
    total = int(buy + sell)
    if total <= MAX_TRADES_30D:
        return "PASS", f"{total:,} trades in 30d ({int(buy):,} buys / {int(sell):,} sells) — under the {MAX_TRADES_30D:,} churn cap"
    return "FAIL", f"{total:,} trades in 30d ({int(buy):,} buys / {int(sell):,} sells) — over the {MAX_TRADES_30D:,} churn cap, bot-like pace"


def _check_green_days(wallet: str, snapshot_green=None):
    if snapshot_green is not None:
        green = snapshot_green.get("green_days")
        window = snapshot_green.get("window_days", GREEN_DAYS_WINDOW)
        as_of = snapshot_green.get("as_of", "")
        if green is None:
            return "UNKNOWN", "green-day count missing from snapshot"
        if green >= GREEN_DAYS_MIN:
            return "PASS", f"{green}/{window} green days as of {as_of} — clears the {GREEN_DAYS_MIN}/{window} bar"
        return "FAIL", f"{green}/{window} green days as of {as_of} — below the {GREEN_DAYS_MIN}/{window} bar"
    green, logged, start = green_days(wallet)
    today = datetime.now(ET).strftime("%Y-%m-%d")
    if logged == 0:
        return "UNKNOWN", (
            f"no green-day history logged for this wallet — "
            f"the log has no entries in {start} to {today}; "
            f"a PASS needs {GREEN_DAYS_MIN}/{GREEN_DAYS_WINDOW} logged green days"
        )
    detail = (
        f"{green}/{GREEN_DAYS_WINDOW} green days in {start} to {today} "
        f"({logged} days logged; unlogged days count as not green)"
    )
    if green >= GREEN_DAYS_MIN:
        return "PASS", detail + f" — clears the {GREEN_DAYS_MIN}/{GREEN_DAYS_WINDOW} bar"
    return "FAIL", detail + f" — below the {GREEN_DAYS_MIN}/{GREEN_DAYS_WINDOW} bar"


# ------------------------------------------------------------------- verdict

# The verdict function only trusts a complete report: every check below
# must be present with a status from ALLOWED_STATUSES. A missing check
# or an unrecognized status is normalized to UNKNOWN ("no evidence"),
# which blocks a PASS. (DOT review, Dec 6, 2026: the previous version
# returned PASS for an empty or partial dict.)
REQUIRED_CHECKS = (
    "pnl_30d",
    "win_rate",
    "pnl_7d",
    "tokens_created",
    "wallet_age",
    "tags",
    "trade_count",
    "green_days",
)
ALLOWED_STATUSES = ("PASS", "FAIL", "UNKNOWN")


def _safe_detail(detail) -> str:
    """Coerce a check detail to a plain string. A non-string detail is
    stringified; an object whose __str__ raises becomes a placeholder
    instead of crashing _verdict when reasons are formatted. (Dot
    re-review, Dec 6, 2026: the previous version returned entry[1]
    unchecked, so a hostile detail could throw inside an f-string.)"""
    if isinstance(detail, str):
        return detail
    try:
        return str(detail)
    except Exception:
        return "<unprintable detail>"


def _coerce_check(name: str, entry) -> tuple[str, str]:
    """Normalize one check entry. A missing entry, a wrong shape (not a
    2-item tuple/list with a string status), or an unrecognized status
    becomes UNKNOWN ("no evidence"). A malformed entry can never crash
    _verdict or silently contribute to a PASS. (Dot re-review, Dec 6,
    2026: the previous version indexed entry[0] unchecked.)"""
    label = name.replace("_", " ")
    if entry is None:
        return ("UNKNOWN", f"{label}: no evidence — check missing from report")
    if not isinstance(entry, (tuple, list)) or len(entry) != 2 or not isinstance(entry[0], str):
        return ("UNKNOWN", f"{label}: invalid check shape — treated as no evidence")
    if entry[0] not in ALLOWED_STATUSES:
        return ("UNKNOWN", f"{label}: invalid status {entry[0]!r} — treated as no evidence")
    return (entry[0], _safe_detail(entry[1]))


def _verdict(checks: dict[str, tuple[str, str]]) -> tuple[str, list[str]]:
    """PASS only if every REQUIRED_CHECKS entry is present and explicitly
    PASS. Anything else names the exact check that decided it. An
    UNKNOWN check blocks a PASS — a verdict never rests on a check that
    did not run, and a missing, misshapen or invalid entry counts as
    not run."""
    normalized: dict[str, tuple[str, str]] = {}
    for name in REQUIRED_CHECKS:
        normalized[name] = _coerce_check(name, checks.get(name))
    # An extra check the contract does not know about is still evidence:
    # a FAIL or UNKNOWN there must not be silently dropped.
    for name, entry in checks.items():
        if name not in REQUIRED_CHECKS:
            normalized[name] = _coerce_check(name, entry)
    checks = normalized

    fails = {k: v for k, v in checks.items() if v[0] in ("FAIL", "UNKNOWN")}
    reasons = []
    if fails:
        for name, (_, detail) in fails.items():
            reasons.append(f"{name.replace('_', ' ')}: {detail}")
        return "FAIL", reasons
    for name, (_, detail) in checks.items():
        reasons.append(f"{name.replace('_', ' ')}: {detail}")
    return "PASS", reasons


def screen_wallet(wallet_address: str, snapshot: dict | None = None) -> ScoutReport:
    """Screen a wallet end to end. Live GMGN data by default; pass a
    dated snapshot dict (see fixtures/) to screen historical inputs
    through the same 8 checks instead."""
    wallet = wallet_address
    if snapshot is not None:
        checks: dict[str, tuple[str, str]] = {}
        pnl30 = _f(snapshot.get("realized_profit_30d"))
        if pnl30 is None:
            checks["pnl_30d"] = ("UNKNOWN", "30d realized PnL missing from snapshot")
        elif pnl30 >= PNL_30D_MIN_USD:
            checks["pnl_30d"] = ("PASS", f"30d realized PnL ${pnl30:,.2f} (bar is ${PNL_30D_MIN_USD:,.0f}+)")
        else:
            checks["pnl_30d"] = ("FAIL", f"30d realized PnL ${pnl30:,.2f} — below the ${PNL_30D_MIN_USD:,.0f} bar")
        wr = _f(snapshot.get("win_rate_30d"))
        if wr is None:
            checks["win_rate"] = ("UNKNOWN", "30d win rate missing from snapshot")
        elif wr >= WIN_RATE_MIN:
            checks["win_rate"] = ("PASS", f"30d win rate {wr * 100:.1f}% (bar is {WIN_RATE_MIN * 100:.0f}%+)")
        else:
            checks["win_rate"] = ("FAIL", f"30d win rate {wr * 100:.1f}% — below the {WIN_RATE_MIN * 100:.0f}% bar")
        pnl7 = _f(snapshot.get("realized_profit_7d"))
        wr7 = _f(snapshot.get("win_rate_7d"))
        wr7_txt = f" (7d win rate {wr7 * 100:.1f}%)" if wr7 is not None else ""
        if pnl7 is None:
            checks["pnl_7d"] = ("UNKNOWN", "7d realized PnL missing from snapshot")
        elif pnl7 > 0:
            strength = "barely positive" if pnl7 < 100 else "recent form agrees with the 30d window"
            checks["pnl_7d"] = ("PASS", f"7d realized PnL ${pnl7:,.2f}{wr7_txt} — {strength}")
        elif pnl7 == 0:
            checks["pnl_7d"] = ("FAIL", f"7d realized PnL $0{wr7_txt} — no recent trading, the 30d run is stale")
        else:
            checks["pnl_7d"] = ("FAIL", f"7d realized PnL ${pnl7:,.2f}{wr7_txt} — recent form is red")
        created = snapshot.get("tokens_created")
        if created is None:
            checks["tokens_created"] = ("UNKNOWN", "tokens created missing from snapshot")
        elif created == 0:
            checks["tokens_created"] = ("PASS", "0 tokens created — a trader, not a deployer")
        else:
            checks["tokens_created"] = ("FAIL", f"{created:,} tokens created — deployer, not a trader")
        age = _f(snapshot.get("wallet_age_days"))
        if age is None:
            checks["wallet_age"] = ("UNKNOWN", "wallet age missing from snapshot")
        elif age >= MIN_AGE_DAYS:
            checks["wallet_age"] = ("PASS", f"wallet is {age:.0f} days old (bar is {MIN_AGE_DAYS}+ days)")
        else:
            checks["wallet_age"] = ("FAIL", f"wallet is only {age:.0f} days old — too young to judge")
        tags = snapshot.get("tags") or []
        bad = [t for t in tags if any(s in str(t).lower() for s in FAIL_TAG_SUBSTRINGS)]
        checks["tags"] = (
            ("FAIL", f"GMGN tags: {', '.join(bad)} — bot / sandwich / arbitrage pattern, not a hand trader")
            if bad else
            ("PASS", f"GMGN tags: {', '.join(tags)} — no bot, sandwich or arbitrage tag"
             if tags else "no GMGN tags — no bot, sandwich or arbitrage tag")
        )
        trades = snapshot.get("trades_30d")
        checks["trade_count"] = (
            ("PASS", f"{trades:,} trades in 30d — under the {MAX_TRADES_30D:,} churn cap")
            if trades is not None and trades <= MAX_TRADES_30D
            else ("FAIL", f"{trades:,} trades in 30d — over the {MAX_TRADES_30D:,} churn cap, bot-like pace")
            if trades is not None else ("UNKNOWN", "trade count missing from snapshot")
        )
        checks["green_days"] = _check_green_days(wallet, snapshot.get("green_days"))
        verdict, reasons = _verdict(checks)
        as_of = snapshot.get("as_of", "undated")
        source = snapshot.get("source", "")
        reasons = [f"HISTORICAL SNAPSHOT as of {as_of} — not live data. {source}"] + reasons
        return ScoutReport(
            wallet=wallet,
            verdict=verdict,
            reasons=reasons,
            checks={k: f"{s}: {d}" for k, (s, d) in checks.items()},
        )

    # Live path — GMGN OpenAPI.
    if not wallet or len(wallet) < 32 or len(wallet) > 44:
        return ScoutReport(wallet, "FAIL",
                           ["wallet: not a valid Solana wallet address"],
                           {"wallet": "FAIL: not a valid Solana wallet address"})
    stats30, err30 = _wallet_stats(wallet, "30d")
    stats7, _ = _wallet_stats(wallet, "7d")
    created, _ = _created_tokens(wallet)
    if stats30 is None and stats7 is None and created is None:
        raise RuntimeError(f"Could not reach GMGN OpenAPI: {err30}")

    checks = {}
    checks["pnl_30d"] = _check_pnl_30d(stats30)
    checks["win_rate"] = _check_win_rate(stats30)
    checks["pnl_7d"] = _check_pnl_7d(stats7)
    checks["tokens_created"] = _check_tokens_created(stats30, created)
    checks["wallet_age"] = _check_wallet_age(stats30)
    checks["tags"] = _check_tags(stats30)
    checks["trade_count"] = _check_trade_count(stats30)
    checks["green_days"] = _check_green_days(wallet)

    verdict, reasons = _verdict(checks)
    return ScoutReport(
        wallet=wallet,
        verdict=verdict,
        reasons=reasons,
        checks={k: f"{s}: {d}" for k, (s, d) in checks.items()},
    )


def format_report(report: ScoutReport) -> str:
    lines = [
        f"Wallet: {report.wallet}",
        f"Verdict: {report.verdict} (study-only — a PASS means worth studying, never copy this wallet)",
        "",
        "Checks:",
    ]
    for check, result in report.checks.items():
        lines.append(f"  [{check}] {result}")
    lines += ["", "Reasons:"]
    for reason in report.reasons:
        lines.append(f"  - {reason}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(prog="agents.scout.agent")
    parser.add_argument("wallet", help="Solana wallet address")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--snapshot", help="path to a dated snapshot JSON (historical fixture, not live data)")
    parser.add_argument("--no-record", action="store_true",
                        help="do not record today's 1d PnL into the green-day log")
    args = parser.parse_args()

    snapshot = None
    if args.snapshot:
        snapshot = json.loads(Path(args.snapshot).read_text())
    report = screen_wallet(args.wallet, snapshot=snapshot)
    if args.json:
        print(json.dumps(report.__dict__, indent=2))
    else:
        print(format_report(report))
    if snapshot is None and not args.no_record:
        note = record_today(args.wallet)
        if note:
            print(f"\n[log] {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
