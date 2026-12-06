# Safety Agent — SPEC

**Job:** take a token address + chain, return a plain-language risk report with a verdict: **SAFE / WATCH / AVOID**.

Built from Paul's EVM token triage protocol (`evm_token_triage` skill) — the same method that found the two frozen Morpho markets (yUSD ~$319K, FUSD ~$301K, both disclosed Nov 23, 2026).

## Checks (in order)

1. **Contract exists and source is verified** — unverified source = AVOID unless everything else is perfect.
2. **Holder concentration** — top 10 holders' share; deployer still holding a large share is a flag.
3. **Deployer history** — has the deployer launched tokens before? Rug history? (Read-only lookups only.)
4. **Mint / pause / blacklist powers** — who can mint, pause, freeze, or change fees; is there a cap; is the power behind a multisig + timelock or a single key?
5. **Governance (Drift lesson)** — admin/owner identity, multisig threshold vs funds at risk, timelock delay, whether signers can move funds or upgrade instantly, who controls the price source / oracle, pre-signing risk.
6. **Oracle liveness** — the feed the token's price depends on: is it updating, or stale / reverting? (A dead feed froze the Morpho markets — this is the check that caught them.)
7. **Liquidity** — Uniswap pool depth, one-sided liquidity, locked/burned LP.
8. **Honeypot flags** — sells blocked, transfer tax changes, max-tx / max-wallet limits that trap buyers.

## Verdict rules

- **AVOID** if any one of: unverified source + concentrated holders, mint power in a single key with no cap, sells blocked, dead oracle with no fallback.
- **WATCH** if: powers exist but are behind a multisig + timelock, or liquidity is thin, or the deployer has a mixed history.
- **SAFE** if: verified source, distributed holders, no dangerous powers or powers behind strong governance, live oracle, real liquidity.
- **Completeness (Dec 6, 2026, DOT review):** SAFE is reserved for a complete report — all 8 checks present with a recognized status (PASS/FAIL/WATCH/UNKNOWN). A missing check or an unrecognized status is treated as UNKNOWN (no evidence) and can never contribute to a SAFE. An UNKNOWN check produces a WATCH verdict, which the gate holds for review.
- Every verdict carries its reasons in plain words — no verdict without evidence.

## Hard rules

- Read-only. Never trades, never moves funds, never publishes anything.
- No finding without a runnable check — every claim in the report names the check that produced it.
- Findings are private by default; the report goes to the user, not to the chain.

## Data sources

- Chain RPCs (Ethereum, Base, BSC, Arbitrum) for on-chain reads.
- Sourcify / explorer APIs for verified source.
- Uniswap API for price + liquidity depth.
- Birdeye / GMGN-style public data for holder and deployer history (read-only).
