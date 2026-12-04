# Demo video script — under 3 minutes

Target: 2:45. One take per section, screen recording + voiceover. No face needed.

## 0:00–0:15 — The hook

One line on screen: "A trade only happens after two independent agents sign off on it."
Voiceover: "Three agents. One checks the token, one checks the wallets, one executes — and the third one can't move until the first two agree."

## 0:15–1:00 — Safety Agent screens a token (45s)

- Paste a real token address.
- Show the checks running: verified source, holders, mint powers, oracle liveness, liquidity.
- Result card: SAFE with reasons. Then run a second, bad token: AVOID, with the exact reason (e.g. "mint power in a single key, no cap").

## 1:00–1:40 — Scout Agent screens a wallet (40s)

- Paste a wallet address.
- Show the checks: win rate, realized PnL, tokens created, age.
- Result: PASS with reasons — and show a FAIL case ("17,518 tokens created as of Dec 4 — deployer, not a trader"; re-pull the live count at recording time).

## 1:40–2:25 — The gated trade (45s)

- User requests a DCA buy.
- Orchestrator shows both verdicts, then the Executor runs in paper mode.
- Then the counter-case: request a buy on the AVOID token — the Orchestrator blocks it on camera and shows why.

## 2:25–2:45 — Close (20s)

- "Three agents, one gate, zero trades on a bad token."
- Repo link on screen. Done.

## Recording checklist

- [ ] Terminal / UI readable at 1080p (bump font size before recording)
- [ ] Real data, no hard-coded values (judges check this)
- [ ] Paper/testnet mode visible on screen during the Executor section
- [ ] Keep it under 3:00 — cut the second example before cutting the gate demo
