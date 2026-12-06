"""Verdict-completeness regression tests (DOT review, Dec 6, 2026).

Run from the repo root with the venv python, no pytest needed:

    .venv/bin/python -m unittest discover -s tests -v

No network: every test builds its check dicts or reports by hand.
Covers DOT findings 1-3:
  1. Safety _verdict must never return SAFE for an incomplete or
     invalid report.
  2. Scout _verdict must never return PASS for an incomplete or
     invalid report.
  3. The gate must approve only a complete SAFE + complete PASS;
     WATCH is held for review, and incomplete reports are blocked.

Plus Dot's Dec 6 re-review hardening:
  4. The gate enforces PASS statuses itself instead of trusting the
     verdict labels, so a report that claims SAFE/PASS while its
     checks say otherwise is blocked.
  5. Status parsing is strict: non-string check values and strings
     without a 'STATUS:' prefix parse to no status.
  6. Malformed check entries (wrong shape) become UNKNOWN instead of
     crashing _verdict.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.orchestrator.orchestrator import _reports_complete, decide  # noqa: E402
from agents.safety import agent as safety_agent  # noqa: E402
from agents.safety.agent import SafetyReport, _verdict as safety_verdict  # noqa: E402
from agents.scout.agent import ScoutReport, _verdict as scout_verdict  # noqa: E402

SAFETY_CHECKS = (
    "contract_verified",
    "holder_concentration",
    "deployer_history",
    "mint_pause_blacklist",
    "governance",
    "oracle_liveness",
    "liquidity",
    "honeypot",
)
SCOUT_CHECKS = (
    "pnl_30d",
    "win_rate",
    "pnl_7d",
    "tokens_created",
    "wallet_age",
    "tags",
    "trade_count",
    "green_days",
)


def safety_checks(**overrides: tuple[str, str]) -> dict[str, tuple[str, str]]:
    checks = {name: ("PASS", f"{name} passed") for name in SAFETY_CHECKS}
    checks.update(overrides)
    return checks


def scout_checks(**overrides: tuple[str, str]) -> dict[str, tuple[str, str]]:
    checks = {name: ("PASS", f"{name} passed") for name in SCOUT_CHECKS}
    checks.update(overrides)
    return checks


def safety_report(verdict: str, checks: dict | None = None) -> SafetyReport:
    if checks is None:
        checks = {k: f"{s}: {d}" for k, (s, d) in safety_checks().items()}
    return SafetyReport(token="0xToken", chain="base", verdict=verdict,
                        reasons=[verdict], checks=checks)


def scout_report(verdict: str, checks: dict | None = None) -> ScoutReport:
    if checks is None:
        checks = {k: f"{s}: {d}" for k, (s, d) in scout_checks().items()}
    return ScoutReport(wallet="Wallet11111111111111111111111111111111",
                       verdict=verdict, reasons=[verdict], checks=checks)


class TestSafetyVerdict(unittest.TestCase):
    def test_all_pass_is_safe(self):
        verdict, _ = safety_verdict(safety_checks())
        self.assertEqual(verdict, "SAFE")

    def test_empty_report_is_not_safe(self):
        verdict, reasons = safety_verdict({})
        self.assertNotEqual(verdict, "SAFE")
        self.assertEqual(verdict, "WATCH")
        self.assertTrue(any("missing from report" in r for r in reasons))

    def test_partial_report_is_not_safe(self):
        checks = safety_checks()
        del checks["liquidity"]
        verdict, reasons = safety_verdict(checks)
        self.assertNotEqual(verdict, "SAFE")
        self.assertEqual(verdict, "WATCH")
        self.assertTrue(any("liquidity" in r for r in reasons))

    def test_invalid_status_is_not_safe(self):
        checks = safety_checks(honeypot=("BOGUS", "unrecognized status"))
        verdict, _ = safety_verdict(checks)
        self.assertNotEqual(verdict, "SAFE")
        self.assertEqual(verdict, "WATCH")

    def test_unknown_check_is_watch(self):
        checks = safety_checks(oracle_liveness=("UNKNOWN", "feed unavailable"))
        verdict, _ = safety_verdict(checks)
        self.assertEqual(verdict, "WATCH")

    def test_single_fail_is_avoid(self):
        checks = safety_checks(honeypot=("FAIL", "sells blocked"))
        verdict, _ = safety_verdict(checks)
        self.assertEqual(verdict, "AVOID")

    def test_verified_only_fail_is_watch(self):
        checks = safety_checks(contract_verified=("FAIL", "source not verified"))
        verdict, _ = safety_verdict(checks)
        self.assertEqual(verdict, "WATCH")

    def test_verified_fail_plus_other_fail_is_avoid(self):
        checks = safety_checks(
            contract_verified=("FAIL", "source not verified"),
            honeypot=("FAIL", "sells blocked"),
        )
        verdict, _ = safety_verdict(checks)
        self.assertEqual(verdict, "AVOID")

    def test_extra_fail_check_is_avoid(self):
        checks = safety_checks()
        checks["surprise_check"] = ("FAIL", "something new failed")
        verdict, _ = safety_verdict(checks)
        self.assertEqual(verdict, "AVOID")

    def test_string_entry_is_not_safe(self):
        # A "PASS: ok" string is not a (status, detail) tuple.
        checks = safety_checks()
        checks["honeypot"] = "PASS: ok"
        verdict, _ = safety_verdict(checks)
        self.assertNotEqual(verdict, "SAFE")

    def test_misshapen_entries_do_not_crash_and_are_not_safe(self):
        for bad in ([], ("PASS",), 42, None):
            checks = safety_checks()
            checks["honeypot"] = bad
            verdict, _ = safety_verdict(checks)  # must not raise
            self.assertNotEqual(verdict, "SAFE")

    def test_evil_detail_does_not_crash(self):
        # A detail object whose __str__ raises must not throw inside
        # _verdict's reason formatting (Dot re-review, Dec 6, 2026).
        class EvilStr:
            def __str__(self):
                raise RuntimeError("boom")

        checks = safety_checks()
        checks["honeypot"] = ("FAIL", EvilStr())
        verdict, reasons = safety_verdict(checks)  # must not raise
        self.assertEqual(verdict, "AVOID")
        self.assertIn("<unprintable detail>", "; ".join(reasons))

    def test_nonstring_detail_is_coerced(self):
        checks = safety_checks()
        checks["honeypot"] = ("PASS", 42)
        verdict, _ = safety_verdict(checks)
        self.assertEqual(verdict, "SAFE")


class TestScoutVerdict(unittest.TestCase):
    def test_all_pass_is_pass(self):
        verdict, _ = scout_verdict(scout_checks())
        self.assertEqual(verdict, "PASS")

    def test_empty_report_is_fail(self):
        verdict, reasons = scout_verdict({})
        self.assertEqual(verdict, "FAIL")
        self.assertTrue(any("missing from report" in r for r in reasons))

    def test_partial_report_is_fail(self):
        checks = scout_checks()
        del checks["green_days"]
        verdict, _ = scout_verdict(checks)
        self.assertEqual(verdict, "FAIL")

    def test_invalid_status_is_fail(self):
        checks = scout_checks(tags=("BOGUS", "unrecognized status"))
        verdict, _ = scout_verdict(checks)
        self.assertEqual(verdict, "FAIL")

    def test_unknown_check_is_fail(self):
        checks = scout_checks(green_days=("UNKNOWN", "no history logged"))
        verdict, _ = scout_verdict(checks)
        self.assertEqual(verdict, "FAIL")

    def test_single_fail_is_fail(self):
        checks = scout_checks(tokens_created=("FAIL", "17,518 tokens created"))
        verdict, _ = scout_verdict(checks)
        self.assertEqual(verdict, "FAIL")

    def test_misshapen_entries_do_not_crash_and_are_fail(self):
        for bad in ("PASS: ok", [], ("PASS",), 42, None):
            checks = scout_checks()
            checks["tags"] = bad
            verdict, _ = scout_verdict(checks)  # must not raise
            self.assertEqual(verdict, "FAIL")

    def test_evil_detail_does_not_crash(self):
        # Scout formats every check's detail into reasons, so even a
        # PASS check with a hostile detail must not throw.
        class EvilStr:
            def __str__(self):
                raise RuntimeError("boom")

        checks = scout_checks()
        checks["tags"] = ("FAIL", EvilStr())
        verdict, reasons = scout_verdict(checks)  # must not raise
        self.assertEqual(verdict, "FAIL")
        self.assertIn("<unprintable detail>", "; ".join(reasons))

    def test_nonstring_detail_is_coerced(self):
        checks = scout_checks()
        checks["pnl_30d"] = ("PASS", 42)
        verdict, _ = scout_verdict(checks)
        self.assertEqual(verdict, "PASS")


class TestGate(unittest.TestCase):
    def test_safe_pass_approves(self):
        approved, reason = decide(safety_report("SAFE"), scout_report("PASS"))
        self.assertTrue(approved, reason)

    def test_watch_pass_is_held_for_review(self):
        approved, reason = decide(safety_report("WATCH"), scout_report("PASS"))
        self.assertFalse(approved)
        self.assertIn("held for review", reason)

    def test_avoid_pass_is_blocked(self):
        approved, _ = decide(safety_report("AVOID"), scout_report("PASS"))
        self.assertFalse(approved)

    def test_safe_fail_is_blocked(self):
        approved, _ = decide(safety_report("SAFE"), scout_report("FAIL"))
        self.assertFalse(approved)

    def test_incomplete_safe_report_is_blocked(self):
        # A report that CLAIMS safe on only 3 checks must not approve.
        partial = {"contract_verified": "PASS: verified",
                   "holder_concentration": "PASS: distributed",
                   "liquidity": "PASS: deep"}
        approved, reason = decide(safety_report("SAFE", partial), scout_report("PASS"))
        self.assertFalse(approved)
        self.assertIn("incomplete", reason)

    def test_incomplete_pass_report_is_blocked(self):
        partial = {"pnl_30d": "PASS: +$17,188",
                   "win_rate": "PASS: 74.4%"}
        approved, reason = decide(safety_report("SAFE"), scout_report("PASS", partial))
        self.assertFalse(approved)
        self.assertIn("incomplete", reason)

    def test_unknown_safety_verdict_is_blocked(self):
        approved, _ = decide(safety_report("BOGUS"), scout_report("PASS"))
        self.assertFalse(approved)

    def test_unknown_scout_verdict_is_blocked(self):
        approved, _ = decide(safety_report("SAFE"), scout_report("?"))
        self.assertFalse(approved)

    def test_reports_complete(self):
        self.assertTrue(_reports_complete(safety_report("SAFE"), scout_report("PASS")))
        partial = {"contract_verified": "PASS: verified"}
        self.assertFalse(_reports_complete(safety_report("SAFE", partial),
                                          scout_report("PASS")))
        bad_status = {k: f"{s}: {d}" for k, (s, d) in safety_checks().items()}
        bad_status["honeypot"] = "BOGUS: unrecognized"
        self.assertFalse(_reports_complete(safety_report("SAFE", bad_status),
                                          scout_report("PASS")))

    def test_safe_verdict_with_fail_check_is_blocked(self):
        # Verdict says SAFE but the checks say otherwise: the gate must
        # enforce the checks, not the label.
        checks = {k: f"{s}: {d}" for k, (s, d) in safety_checks().items()}
        checks["honeypot"] = "FAIL: obvious honeypot"
        approved, reason = decide(safety_report("SAFE", checks), scout_report("PASS"))
        self.assertFalse(approved)
        self.assertIn("not all PASS", reason)

    def test_pass_verdict_with_fail_check_is_blocked(self):
        checks = {k: f"{s}: {d}" for k, (s, d) in scout_checks().items()}
        checks["tokens_created"] = "FAIL: 17,518 tokens created"
        approved, reason = decide(safety_report("SAFE"), scout_report("PASS", checks))
        self.assertFalse(approved)
        self.assertIn("not all PASS", reason)

    def test_fake_split_object_is_blocked(self):
        # An object with a crafted split() must not fake a PASS status.
        class FakeSplit:
            def split(self, sep, maxsplit=None):
                return ["PASS"]

        fake_safety = {name: FakeSplit() for name in SAFETY_CHECKS}
        fake_scout = {name: FakeSplit() for name in SCOUT_CHECKS}
        self.assertFalse(_reports_complete(safety_report("SAFE", fake_safety),
                                          scout_report("PASS", fake_scout)))
        approved, _ = decide(safety_report("SAFE", fake_safety),
                             scout_report("PASS", fake_scout))
        self.assertFalse(approved)

    def test_status_without_colon_is_blocked(self):
        checks = {name: "PASS" for name in SAFETY_CHECKS}
        self.assertFalse(_reports_complete(safety_report("SAFE", checks),
                                          scout_report("PASS")))
        approved, _ = decide(safety_report("SAFE", checks), scout_report("PASS"))
        self.assertFalse(approved)

    def test_nonstring_check_value_is_blocked(self):
        checks = {name: 1 for name in SAFETY_CHECKS}
        self.assertFalse(_reports_complete(safety_report("SAFE", checks),
                                          scout_report("PASS")))
        approved, _ = decide(safety_report("SAFE", checks), scout_report("PASS"))
        self.assertFalse(approved)


class TestProviderNulls(unittest.TestCase):
    """Provider-data outage regression: DexScreener returns
    {"pairs": null} for tokens with no pairs (CRD, Dec 6, 2026).
    The screen must degrade, not crash with TypeError."""

    def test_dexscreener_null_pairs_returns_empty_list(self):
        original = safety_agent.http_get_json
        safety_agent.http_get_json = lambda *a, **k: ({"pairs": None}, None)
        try:
            pairs, err = safety_agent._dexscreener_pairs(
                "ethereum", "0x2a05c149c47a4a7c840cd3cf575c7f6bf08989df")
        finally:
            safety_agent.http_get_json = original
        self.assertEqual(pairs, [])
        self.assertIsNone(err)

    def test_dexscreener_missing_pairs_key_returns_empty_list(self):
        original = safety_agent.http_get_json
        safety_agent.http_get_json = lambda *a, **k: ({}, None)
        try:
            pairs, err = safety_agent._dexscreener_pairs("ethereum", "0xToken")
        finally:
            safety_agent.http_get_json = original
        self.assertEqual(pairs, [])


if __name__ == "__main__":
    unittest.main()
