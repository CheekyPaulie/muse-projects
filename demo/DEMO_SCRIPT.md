# Demo video script — 2–4 minutes (hard window: anything else auto-rejects)

Target: ~2:45. One take per section, screen recording + voiceover.
No face needed. Minimum 720p, audio required, NO music.

## Timing budget (measured Dec 5)

- `python -m agents.orchestrator --demo` (2 cases) runs ~60s wall time.
- `python -m agents.orchestrator --demo-watch` (3 cases) runs ~2m20s wall time.
- Record in sections and trim the waiting — the Safety screens take
  ~15s each (live API/RPC calls) and the checker re-runs them, so do
  NOT record one uncut terminal session. Narrate over the trimmed
  output. If it runs long, cut the WATCH case (1b) before cutting the
  gate demo.

## 0:00–0:15 — The hook

One line on screen: "A trade only happens after two independent agents sign off on it."
Voiceover: "Three agents. One checks the token, one checks the wallets, one executes — and the third one can't move until the first two agree."

## 0:15–1:00 — Safety + Scout, the good side (45s)

Run (already on screen, or cut to the card):

```bash
python -m agents.orchestrator --demo
```

- CASE 1 prints first: WETH on Base.
- Safety card: **SAFE** — verified Sourcify exact match, 5.3M holders,
  system predeploy (no deployer by design), $85.9M liquidity.
  (Numbers are live at run time — re-read them off the card, do not
  quote these from memory.)
- Scout card: **PASS** — 30d +$17,188 at 74.4%, 7d +$3,174 at 83.3%,
  0 tokens created, 13/14 green days. The card says, in full:
  **"HISTORICAL SNAPSHOT as of 2026-11-19 — not live data."**
  Say that line out loud on camera. The wallet FAILS live today
  (7d PnL $0, 0/14 green days as of Dec 5) — see "Re-check live"
  below.
- Checker line: "both re-screens agree (Safety SAFE, Scout PASS);
  verdict corroborated by 5 independent sources: DexScreener, GoPlus,
  RPC, Sourcify, honeypot.is."

## 1:00–1:40 — The gated trade executes (40s)

Same `--demo` run, CASE 1 continues on the same card:

- Decision: **EXECUTED (PAPER)**.
- Read the execution lines: "$10.00 -> ~0.00742 WETH at ~$1,347.79
  per token", "Pool 0x6c56…, fee 0.30%, quote source:
  uniswap-v3-quoter-v2", "Slippage observed: 0.0% (cap 1.0%)",
  "Leg 1/7 — 6 legs remaining". (Price is live — read it off screen.)
- Point at "PAPER — no real funds" on the card. That line must be
  visible during the Executor section.
- Optional WATCH case (`--demo-watch`, CASE 1b): USDC on Ethereum is
  **WATCH** (mint/pause/blacklist behind a single key) — the gate
  **HOLDS it for review** and the trade is blocked (changed Dec 6,
  2026, on the DOT review; the gate used to approve it with a halved
  leg). Include only if the video is under time; cut this before
  cutting the block.

## 1:40–2:25 — The blocked trade (45s)

Same `--demo` run, CASE 2:

- Decision: **BLOCKED**. Read the reasons off the card: "top 10
  holders own 100.0% of supply (98.8% in private wallets), 2 holders
  in total", "mint power in a single key with no cap", "honeypot.is
  flags a honeypot … 100% sell tax".
- Say: "The Executor never runs. No transaction, no funds moved."
  The card has no execution lines — that absence is the point.
- NOTE (Dec 5 drift): CRD's source has since been verified on
  Sourcify — on Dec 3 it was unverified. The AVOID now rests on the
  other three FAILs (holders, mint, honeypot). Do NOT say "unverified
  source" for CRD on camera; the live card is the source of truth.

## 2:25–2:45 — Close (20s)

- "Three agents, one gate, zero trades on a bad token."
- Repo link on screen. Done.

## Re-check live before recording (Sunday morning, non-negotiable)

```bash
python -m agents.safety.agent 0x4200000000000000000000000000000000000006 base
python -m agents.safety.agent 0x2a05c149c47a4a7c840cd3cf575c7f6bf08989df ethereum
python -m agents.scout.agent CccSh2xwBvmiwiUwZRjQvktwTQHz8yypSPCKM3tHy1eU --no-record
```

- WETH Base must still be SAFE and CRD still AVOID. If CRD's verdict
  changed, pick the demo's AVOID case from whatever screens AVOID
  live that morning — do not present a stale verdict.
- The Scout PASS case is the **Nov 19 snapshot only**. If a live
  wallet passes the morning of the video, use it live instead and
  drop the snapshot; otherwise keep the snapshot and say its date
  out loud. Never present the snapshot as live data.
- Start from a clean daily ledger so the card reads "daily total now
  $10.00" on CASE 1 (delete `agents/executor/daily_ledger.json`
  before recording; it is gitignored and regenerates).

## Recording checklist

- [ ] Terminal / UI readable at 1080p (bump font size before recording)
- [ ] Real data, no hard-coded values (judges check this)
- [ ] Paper mode visible on screen during the Executor section
      ("Executed (PAPER — no real funds)" on the card)
- [ ] Scout PASS labelled with its Nov 19, 2026 date, out loud
- [ ] Video is 2:00–4:00 total, minimum 720p, audio, NO music
- [ ] Keep it under 4:00 — cut the WATCH case before cutting the gate demo
