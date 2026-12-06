# Orchestrator — SPEC

**Job:** the gatekeeper. It takes a user's request, sends it to the Safety Agent and the Scout Agent, and only lets the Executor act when **both** clear it.

## The gate rule

```
trade approved  ⟺  Safety verdict == SAFE (complete report)
                    AND Scout verdict == PASS (complete report)
                    AND guardrails (size, slippage, daily cap) all pass
```

Anything else = blocked, with the reasons in plain words.

- **WATCH is held for review, never approved** (changed Dec 6, 2026, on
  the DOT review — the previous rule approved WATCH + PASS with a
  halved leg). Safety uses WATCH both for known caution flags and for
  missing evidence (UNKNOWN), and the gate approves on neither.
- **Completeness is validated at the gate, independently of the verdict
  functions:** both reports must carry all 8 checks with recognized
  statuses, or the trade is blocked.
- **The gate enforces the verdict itself (Dec 6, 2026, Dot re-review):**
  every required Safety check must be PASS and every required Scout
  check must be PASS. A report whose verdict string says SAFE/PASS
  while its checks say otherwise is blocked. Check values are parsed
  strictly — non-strings and strings without a `STATUS:` prefix parse
  to no status at all.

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

- The Orchestrator never overrides a Safety AVOID or WATCH, or a Scout FAIL.
- The Orchestrator never invents a trade plan — plans come from the user.
- Everything is logged: every verdict, every gate decision, every execution.
