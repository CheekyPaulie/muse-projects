# Scout Agent — SPEC

**Job:** take a wallet address, return a study-only verdict: **PASS / FAIL + reasons**. It studies wallets. It never copies them, never trades, never posts.

Built from Paul's wallet-screening work: the 10-of-14 green-day bar, the top-100 leaderboard classification (bots, deployers, and paper traders filtered out), and the low-follower/high-profit angle.

## Checks (in order)

1. **30-day realized PnL** — positive and meaningful (the bar Paul uses is $2,500+; consistency matters more than size).
2. **Win rate** — 55%+ over 30 days.
3. **7-day realized PnL** — positive (recent form, not just an old run).
4. **Tokens created** — zero. A wallet that deployed tokens is a deployer, not a trader — FAIL.
5. **Wallet age** — 30+ days old. A wallet younger than that hasn't proven anything — FAIL (watch until it ages in).
6. **KOL / bot tags** — any known bot, sandwich, or arbitrage tag = FAIL.
7. **Trade count sanity** — extreme churn (thousands of trades) is bot-like — FAIL.
8. **Green-day consistency** — green days out of the last 14; the bar is 10/14 for a paper-copy trial.

## Verdict rules

- **PASS** only if every check clears. A PASS means "worth studying" — never "copy this wallet".
- **Completeness (Dec 6, 2026, DOT review):** PASS requires every one of the 8 checks to be present and explicitly PASS. A missing check or an unrecognized status is treated as UNKNOWN, which blocks a PASS (verdict FAIL).
- **FAIL** names the exact check that failed (e.g. "16,522 tokens created — deployer, not a trader").
- A wallet that fails the age bar goes on a watch list with a re-check date, not in the bin.

## Hard rules

- **Analysis only.** Never trades, never copies, never publishes a Callout, never touches any account.
- Study-only verdicts. A PASS is not a recommendation to trade — it is a candidate for further study.
- Read-only data: public leaderboards and public wallet data only.

## Data sources

- pump.fun public API (leaderboards, profiles, realized + unrealized PnL, follower counts).
- GMGN as the verification check (realized profit, win rate, tokens created, tags).
