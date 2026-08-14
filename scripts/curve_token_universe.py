#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import sys

from degenbot.curve.token_universe import CURVE_MAIN_POOLS_API_URL, load_curve_token_universe


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="List Curve API token universe.")
    parser.add_argument("--profile", choices=("stable", "all"), default="stable")
    parser.add_argument("--url", default=CURVE_MAIN_POOLS_API_URL)
    parser.add_argument("--format", choices=("json", "tokens", "env"), default="json")
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    universe = load_curve_token_universe(profile=args.profile, url=args.url)
    if args.format == "tokens":
        sys.stdout.write(",".join(universe.tokens) + "\n")
        return 0
    if args.format == "env":
        sys.stdout.write("CURVE_MONITOR_TOKENS=" + ",".join(universe.tokens) + "\n")
        return 0
    sys.stdout.write(
        json.dumps(
            {
                "profile": args.profile,
                "count": len(universe.tokens),
                "tokens": universe.tokens,
                "skipped_native_symbols": universe.skipped_native_symbols,
            },
            sort_keys=True,
        )
        + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
