# Trident — three agents, one platform

**ETHGlobal Agentic Markets, Dec 3–6, 2026 — submissions close Sun Dec 6,
12:00 p.m. ET.** All three agents are built: Safety (Dec 3), Scout
(Dec 4), Executor + Orchestrator gate (Dec 5). Demo: `python -m
agents.orchestrator --demo` — a good trade executes on paper, a bad
trade is blocked on camera.

## The idea in one line

A trade only happens after two independent agents sign off on it — and a bad token gets blocked on camera.

## The three agents

| Agent | Job | Input → Output |
|---|---|---|
| **Safety** | Screens tokens | Token address + chain → risk report + verdict (SAFE / WATCH / AVOID) |
| **Scout** | Screens wallets | Wallet address → study-only verdict (PASS / FAIL + reasons) |
| **Executor** | Uniswap DCA | Approved trade plan → swaps, paper/testnet mode in the demo |

**Orchestrator** sits above them: it only lets the Executor act when Safety says the token is not AVOID and Scout says the wallet pattern is real. The agents talk to each other peer-to-peer (Gensyn AXL track) and a second agent verifies the first agent's claims before anything executes.

## Why this wins prizes

- **0G — Best Autonomous Agents ($7,500):** three working agents + a swarm pattern.
- **Gensyn — Best Application of AXL ($5,000):** agents communicate peer-to-peer with no central coordinator; the checker agent verifies the screener's claims.
- **Uniswap Foundation — Best Uniswap API integration ($5,000):** the Executor swaps and settles through the Uniswap API. Requires `FEEDBACK.md` in the repo root.
- **ENS — Best ENS Integration for AI Agents ($2,500):** each agent gets its own onchain name/identity.
- **Crestal / IntentKit ($2,000):** build the agents as IntentKit skills if time allows.

## Quickstart

```bash
cp .env.example .env   # fill in API keys — never commit .env
pip install -r requirements.txt
python -m agents.orchestrator --demo          # gated demo: paper trade + blocked trade
python -m agents.orchestrator --demo-watch    # demo plus the WATCH approved-with-caution case
python -m agents.safety.agent <token> <ethereum|base>   # screen one token
python -m agents.scout.agent <wallet> [--snapshot <path>]  # screen one wallet
python -m agents.executor.agent --token <addr> --chain base --amount-usd 10  # one paper leg
```

No API keys are needed for the demo: Safety, Scout, and the Executor's
Uniswap V3 quoter all work off public APIs/RPCs. `UNISWAP_API_KEY` is
optional (Labs API quote path); `GMGN_API_KEY` is optional for Scout.
`TRIDENT_KILL_SWITCH=1` (or a file `agents/executor/KILL_SWITCH`)
stops the Executor at once. Guardrail defaults: $100 max per swap,
1% slippage cap, $500/day cap — see `agents/executor/agent.py`.

## Repo layout

```
agents/
  safety/      Safety Agent — token screening (see agents/safety/SPEC.md)
  scout/       Scout Agent — wallet screening (see agents/scout/SPEC.md)
  executor/    Executor — Uniswap DCA, guardrailed (see agents/executor/SPEC.md)
  orchestrator/ Orchestrator — gates the Executor on both verdicts
demo/          3-minute demo video script
docs/          Submission checklist
```

## Rules the build follows

- **Read-only analysis, always.** Safety and Scout never trade, never move funds, never publish anything.
- **Paper / testnet mode in the demo.** The Executor never touches real money during the hackathon. Live execution is not implemented — `paper_mode=False` is refused.
- **No automation of pump.fun Callouts or trading.** Scout is analysis only — it studies wallets, it does not copy them and it does not post.
- **Built Dec 3–6.** The scaffold was structure + specs; the agent logic was written during the event.
