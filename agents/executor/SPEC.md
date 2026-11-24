# Executor Agent (Uniswap DCA) — SPEC

**Job:** take an approved trade plan and execute it through the Uniswap API — dollar-cost-averaging on a schedule, with guardrails.

## Guardrails (non-negotiable)

- **Max trade size** per swap (set in config, default small).
- **Slippage cap** — aborts the swap if the price moves past it.
- **Daily cap** — total volume per day; stops when hit.
- **Kill switch** — one command stops all activity immediately.
- **Paper / testnet mode in the demo** — no real funds during the hackathon. Real-money mode requires a separate, explicit user confirmation and is out of scope for the demo.
- **Only acts on an approved plan** — the Executor never invents a trade. It only executes what the Orchestrator approved after both other agents cleared it.

## Flow

1. Receive an approved plan from the Orchestrator (token, amount, schedule, chain).
2. Fetch live price + liquidity via the Uniswap API.
3. Check guardrails (size, slippage, daily cap). Any breach = abort + report why.
4. Execute the swap (paper/testnet in the demo).
5. Report back: what executed, at what price, what was skipped and why.

## Data sources

- Uniswap API (price, liquidity, swap execution).
- The Safety Agent's verdict and the Scout Agent's verdict, via the Orchestrator — never direct chain reads of its own.
