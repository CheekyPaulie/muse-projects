"""Orchestrator CLI — `python -m agents.orchestrator --demo`.

Dec 3: stub demo (Safety is live; the gated demo lands Dec 5).
Dec 5: --demo runs the full gated trade end to end.
"""

import argparse
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="agents.orchestrator")
    parser.add_argument("--demo", action="store_true", help="run the demo flow")
    args = parser.parse_args(argv)
    if args.demo:
        print("Trident Orchestrator — demo stub (Dec 3).")
        print("Safety agent is live: python -m agents.safety.agent <token> <chain>")
        print("Gated demo (Safety + Scout + Executor) lands Dec 5.")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
