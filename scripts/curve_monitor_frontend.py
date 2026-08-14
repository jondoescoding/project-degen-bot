#!/usr/bin/env python3

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import TYPE_CHECKING

from degenbot.curve.frontend import (
    DEFAULT_FRONTEND_HOST,
    DEFAULT_FRONTEND_PORT,
    run_dashboard_server,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


DEFAULT_DB_PATH = Path("/root/.config/degenbot/curve_monitor.db")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only Curve monitor dashboard.")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--host", default=DEFAULT_FRONTEND_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_FRONTEND_PORT)
    parser.add_argument("--mode", default="fork")
    parser.add_argument(
        "--fork-rpc-url", default=os.environ.get("ETH_RPC_URL", "http://127.0.0.1:8545")
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    run_dashboard_server(
        db_path=args.db_path,
        host=args.host,
        port=args.port,
        mode=args.mode,
        dry_run=True,
        fork_rpc_url=args.fork_rpc_url,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
