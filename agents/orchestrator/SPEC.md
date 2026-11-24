# Orchestrator — SPEC

**Job:** the gatekeeper. It takes a user's request, sends it to the Safety Agent and the Scout Agent, and only lets the Executor act when **both** clear it.

## The gate rule

```
trade approved  ⟺  Safety verdict != AVOID
                    AND Scout verdict == PASS
                    AND guardrails (size, slippage, daily cap) all pass
```

Anything else = blocked, with the reasons in plain words.

## How the agents talk (Gensyn AXL track)

- The agents communicate peer-to-peer with no central coordinator deciding for them: Safety and Scout each return their own signed verdict, and a **checker step** has a second agent verify the first agent's claims (e.g. Scout re-checks the token the Safety Agent cleared, Safety re-checks the wallet pattern Scout passed) before the Orchestrator acts.
- If the two agents disagree, the trade is blocked and the disagreement is shown to the user. Disagreement is a feature, not a bug — it is the demo's best moment.

## What the user sees

For every request, one plain-language card:

- Token: SAFE / WATCH / AVOID (+ 2–3 reasons)
- Wallet pattern: PASS / FAIL (+ the check that decided it)
- Decision: EXECUTED / BLOCKED (+ why)
- If executed: price, size, what was skipped

## Hard rules

- The Orchestrator never overrides a Safety AVOID or a Scout FAIL.
- The Orchestrator never invents a trade plan — plans come from the user.
- Everything is logged: every verdict, every gate decision, every execution.
