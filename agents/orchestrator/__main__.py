"""Orchestrator CLI.

  python -m agents.orchestrator --demo
      Full gated demo end to end: good trade executes on paper, then
      the AVOID token is blocked on camera. (Add --demo-watch for the
      WATCH-approved-with-caution case too.)

  python -m agents.orchestrator --token <addr> --chain <ethereum|base> \\
      --wallet <solana wallet> --amount-usd 10 --schedule "daily x 7" \\
      [--snapshot <path>] [--pay-token <addr>]
      One real gated request. The plan comes from the user — the
      Orchestrator never invents one. Paper mode is always on in this
      build; --no-paper is refused by the Executor.
"""

import argparse
import json
import sys
from pathlib import Path

from agents.executor.agent import TradePlan
from agents.orchestrator.orchestrator import run_demo, run_request


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="agents.orchestrator")
    parser.add_argument("--demo", action="store_true",
                        help="run the demo flow (good trade + blocked trade)")
    parser.add_argument("--demo-watch", action="store_true",
                        help="demo flow plus the WATCH approved-with-caution case")
    parser.add_argument("--token", help="token contract address to buy")
    parser.add_argument("--chain", default="base", help="ethereum | base")
    parser.add_argument("--wallet", help="Solana wallet address to screen")
    parser.add_argument("--amount-usd", type=float, default=10.0)
    parser.add_argument("--schedule", default="daily x 7")
    parser.add_argument("--pay-token", default=None,
                        help="token to pay with (default: chain USDC)")
    parser.add_argument("--snapshot",
                        help="path to a dated Scout snapshot JSON "
                        "(historical fixture, not live data)")
    parser.add_argument("--paper", dest="paper", action="store_true",
                        default=True, help="paper mode (default; only mode)")
    parser.add_argument("--no-paper", dest="paper", action="store_false",
                        help="request live execution (refused: not implemented)")
    args = parser.parse_args(argv)

    if args.demo or args.demo_watch:
        return run_demo(watch=args.demo_watch)

    if not args.token or not args.wallet:
        parser.print_help()
        print("\nGive --token and --wallet for a real request, or --demo.")
        return 2

    snapshot = None
    if args.snapshot:
        snapshot = json.loads(Path(args.snapshot).read_text())
        print(f"NOTE: Scout is screening a HISTORICAL SNAPSHOT "
              f"({args.snapshot}) — not live data.")
    plan = TradePlan(token=args.token, chain=args.chain,
                     amount_usd=args.amount_usd, schedule=args.schedule,
                     pay_token=args.pay_token)
    result = run_request(args.token, args.chain, args.wallet, plan,
                         snapshot=snapshot, paper_mode=args.paper)
    print(result["card"])
    return 0 if result["decision"].startswith("EXECUTED") else 1


if __name__ == "__main__":
    raise SystemExit(main())
