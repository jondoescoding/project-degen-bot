#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import sys
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from degenbot.curve.discovery import CurveMetaRegistryDiscovery
from degenbot.curve.quote_watcher import (
    DEFAULT_CHAIN_ID,
    DEFAULT_RPC_ENV_VAR,
    DEFAULT_THRESHOLD,
    configure_web3,
    parse_token_quantity,
)
from degenbot.curve.route_scanner import (
    CurveRouteScannerConfig,
    OnChainCurveRouteQuoter,
    build_token_graph,
    evaluate_route,
    find_two_hop_cycles,
)
from degenbot.erc20 import Erc20Token

if TYPE_CHECKING:
    from collections.abc import Sequence


DEFAULT_START_TOKEN = "0x6B175474E89094C44Da98b954EedeAC495271d0F"  # noqa: S105
DEFAULT_VIA_TOKEN = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"  # noqa: S105
BASIS_POINT_SCALE = 10_000


def _positive_decimal(value: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        msg = "value must be a decimal"
        raise argparse.ArgumentTypeError(msg) from exc
    if not parsed.is_finite() or parsed <= 0:
        msg = "value must be greater than zero"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        msg = "value must be zero or greater"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        msg = "value must be greater than zero"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _basis_points(value: str) -> int:
    parsed = _non_negative_int(value)
    if parsed > BASIS_POINT_SCALE:
        msg = f"value must be {BASIS_POINT_SCALE} or less"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Dry-run Curve two-hop route scanner.")
    parser.add_argument("--chain-id", type=_positive_int, default=DEFAULT_CHAIN_ID)
    parser.add_argument("--rpc-url", default=None, help=f"Defaults to ${DEFAULT_RPC_ENV_VAR}.")
    parser.add_argument("--start-token", default=DEFAULT_START_TOKEN)
    parser.add_argument("--via-token", default=DEFAULT_VIA_TOKEN)
    parser.add_argument("--amount-in", type=_positive_decimal, default=Decimal(1))
    parser.add_argument("--threshold", type=_positive_decimal, default=DEFAULT_THRESHOLD)
    parser.add_argument("--gas-estimate-wei", type=_non_negative_int, default=0)
    parser.add_argument("--slippage-bps", type=_basis_points, default=0)
    parser.add_argument("--max-stale-blocks", type=_non_negative_int, default=2)
    parser.add_argument("--max-pools", type=_positive_int, default=6)
    return parser


def emit_record(record: dict[str, object], *, error: bool = False) -> None:
    output = json.dumps(record, sort_keys=True) + "\n"
    if error:
        sys.stderr.write(output)
    else:
        sys.stdout.write(output)
    sys.stdout.flush()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_arg_parser()
    namespace = parser.parse_args(argv)
    namespace.rpc_url = namespace.rpc_url or os.environ.get(DEFAULT_RPC_ENV_VAR)
    if not namespace.rpc_url:
        parser.error(f"--rpc-url is required unless {DEFAULT_RPC_ENV_VAR} is set")
    return namespace


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        w3 = configure_web3(rpc_url=args.rpc_url, chain_id=args.chain_id)
        start_token = Erc20Token(args.start_token, chain_id=args.chain_id, silent=True)
        amount_in = parse_token_quantity(args.amount_in, start_token.decimals)
        discovery = CurveMetaRegistryDiscovery.from_web3(w3=w3, chain_id=args.chain_id)
        pools = discovery.find_pools_for_pair(args.start_token, args.via_token)
        metadata = [
            discovery.get_pool_metadata(pool, token_in=args.start_token, token_out=args.via_token)
            for pool in pools[: args.max_pools]
        ]
        graph = build_token_graph(metadata)
        routes = find_two_hop_cycles(
            graph,
            start_token=start_token.address,
            via_token=Erc20Token(args.via_token, chain_id=args.chain_id, silent=True).address,
        )
        block_number = w3.eth.block_number
        scanner_config = CurveRouteScannerConfig(
            amount_in=amount_in,
            threshold=args.threshold,
            gas_estimate_wei=args.gas_estimate_wei,
            slippage_bps=args.slippage_bps,
            quote_block=block_number,
            current_block=block_number,
            max_stale_blocks=args.max_stale_blocks,
        )
        quoter = OnChainCurveRouteQuoter(w3=w3)
        if not routes:
            emit_record({
                "event": "curve_route_candidates_empty",
                "dry_run": True,
                "pool_count": len(pools),
                "metadata_count": len(metadata),
            })
            return 0

        for route in routes:
            try:
                record = evaluate_route(route, quoter=quoter, config=scanner_config).to_record()
            except Exception as exc:  # noqa: BLE001 - scanner keeps evaluating other candidates
                record = {
                    "event": "curve_route_candidate_error",
                    "dry_run": True,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "hops": [hop.to_record() for hop in route],
                }
            emit_record(record)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI should emit a concise structured failure
        emit_record(
            {
                "event": "curve_route_scanner_error",
                "dry_run": True,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            error=True,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
