# FEEDBACK.md — Uniswap API integration

Required for Uniswap Foundation prize eligibility. Filled in Dec 5, 2026,
during the Executor build (ETHGlobal Agentic Markets).

## What we built with the Uniswap API

- The Executor agent (`agents/executor/agent.py`) fetches a live price
  before any swap and simulates the DCA leg in **paper mode** — no real
  funds, no transaction is ever sent.
- Price path, in order:
  1. **Uniswap Labs Trading API** (`POST https://api.uniswap.org/v2/quote`,
     `x-api-key` header) — tried first, but only when `UNISWAP_API_KEY`
     is set. No key was available for this build, so this path was
     implemented but **not exercised live**; the code falls back cleanly
     on any non-200 response or parse failure.
  2. **Uniswap V3 QuoterV2 on-chain** (`quoteExactInputSingle`) over the
     project's public-RPC failover — this is the working path. It picks
     the fee tier (0.05% / 0.30% / 1.00%) whose pool has the deepest
     on-chain `liquidity()`, and records pool address, fee tier, block
     number, and quote source in every execution record.
  3. **Liquidity (USD)** comes from DexScreener's Uniswap pairs for the
     token, corroborating the on-chain pool. A leg over 5% of that
     liquidity is aborted.
- The Safety Agent uses Uniswap liquidity depth as one of its token
  checks (thin or one-sided liquidity is a risk flag).
- Live results from the Dec 5 test runs (all real, no hard-coded prices):
  - `$10 USDC -> 0.007443 WETH` on Base (fee 0.05% pool
    `0xd0b5…`, block 66590743; implied WETH $1,343.46). The Executor
    picks the deepest pool, so the executed leg used the 0.30% pool
    `0x6c56…` instead: `$10 -> 0.0074195 WETH at $1,347.79`.
  - `$5 of WETH -> 5.0000 USDC` on Ethereum (fee 0.30% pool `0x8ad5…`,
    block 26566901; $1.0000/USDC). The WATCH-case leg, halved to $5.
  - Sola-tan (a WATCH token) has **no Uniswap V3 pool at any fee tier**
    on Ethereum — `getPool` returns the zero address — so it cannot be
    quoted and was not used as a demo trade.

## What worked

- **QuoterV2 over a public RPC needs no API key and just works.**
  `quoteExactInputSingle` is a read-only `eth_call`; with the shared
  RPC failover (`agents/common.py`) it quoted on the first try on both
  Ethereum and Base. This is what makes the demo reproducible from a
  fresh clone with no keys at all.
- **The canonical deployment addresses are the same across chains for
  the original CREATE2 set, but Base is different.** Ethereum's factory
  (`0x1F98431c8aD98523631AE4a59f267346ea31F984`) and QuoterV2
  (`0x61fFE014bA17989E743c5F6cB21bF9697530B21e`) do not exist on Base;
  Base uses factory `0x33128a8fC17869897dcE68Ed026d694621f6FDfD` and
  QuoterV2 `0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a`. We verify both
  with `eth_getCode` before quoting — a wrong address fails loudly
  instead of quoting against nothing.
- **DexScreener as a USD-liquidity corroborator** was easy and fast
  (one GET, no key): WETH on Base reports $86.7M total Uniswap
  liquidity across 13 Uniswap pairs (DexScreener caps at 30 pairs, so
  this is a lower bound — same caveat Safety already documents).
- **The slippage guard works for real:** the WATCH leg re-quoted
  0.0478% away from its first quote during the demo run and executed;
  the stubbed guardrail test aborts at a 3.35% move, past the 1% cap.

## What was confusing or missing

- **The Labs Trading API quote endpoint is not usable without a key,
  and the key path is undocumented for hackathon use.** There is no
  public/demo key, no sandbox, and the docs do not state the exact
  request/response schema for `POST /v2/quote` in one place (field
  names like `tokenInChainId` / `amount` / `type: EXACT_INPUT` had to
  be pieced together from SDK code and examples). Because no key was
  available, that path is implemented but unverified — the honest
  statement is that the demo runs on the on-chain quoter, not the Labs
  API. A documented no-key or demo-key quote endpoint would have let
  us exercise the "real" API path.
- **Fee-tier units are a footgun.** QuoterV2 fees are in hundredths of
  a basis point (500 = 0.05%, 3000 = 0.30%), and our first card print
  labelled a 0.30% pool as "3000 bps". The bug was caught in testing,
  but the unit is easy to misread.
- **No canonical address list in one machine-readable place.**
  `developers.uniswap.org` lists deployments per chain, but Base's
  different factory/quoter addresses are only visible on the Base page
  — nothing warns you that the Ethereum addresses do not carry over.
  We caught this only because `eth_getCode` returned empty for the
  Ethereum addresses on Base during probing.
- **QuoterV2 quotes revert instead of returning an error** when a pool
  has no liquidity at the quoted size, so "no pool" and "pool exists
  but cannot quote this size" look identical from the caller's side;
  we treat both as "no quote" and try the next fee tier.
- **DexScreener's 30-pair cap** means total liquidity is a lower bound
  for widely-paired tokens (WETH: 30 pairs returned, 13 Uniswap). Fine
  for a guardrail, but the number is not exact.

## What we'd change

- A **keyless or demo-key quote endpoint** on api.uniswap.org with a
  documented schema would let hackathon projects use the Labs API
  without an approval flow — right now the on-chain quoter is the only
  path that works out of the box.
- A **single deployments JSON** (chain -> factory/quoter/router) from
  Uniswap, instead of per-chain docs pages, so integrators cannot
  silently use Ethereum addresses on an L2.
- A **quote endpoint that returns a structured error** (no pool /
  insufficient liquidity / amount too small) instead of a revert,
  so callers can tell the user why a quote failed.
- A **paper-trading flag in the API itself** (a quote-and-simulate
  mode that returns the expected execution without a wallet) would
  make demo/hackathon integrations honest by construction.
