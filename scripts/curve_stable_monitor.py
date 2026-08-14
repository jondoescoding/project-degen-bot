#!/usr/bin/env python3

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING

from web3 import Web3

from degenbot.curve.monitor import (
    DEFAULT_STABLECOINS,
    MonitorEventStore,
    StablecoinMonitorConfig,
    TelegramReporter,
    build_error_record,
    format_telegram_event,
    run_monitor_iteration,
)
from degenbot.curve.quote_watcher import DEFAULT_CHAIN_ID, DEFAULT_RPC_ENV_VAR, configure_web3
from degenbot.curve.route_scanner import OnChainCurveRouteQuoter
from degenbot.curve.simulation import simulate_candidate_record
from degenbot.curve.token_universe import CURVE_MAIN_POOLS_API_URL, load_curve_token_universe

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import TextIO


DEFAULT_DB_PATH = Path("/root/.config/degenbot/curve_monitor.db")
DEFAULT_MODE = "fork"
DEFAULT_AAVE_V3_POOL_ADDRESSES_PROVIDER = "0x2f39d218133AFaB8F2B819B1066c7E434Ad94E9e"
MIN_TOKEN_SYMBOLS = 2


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


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        msg = "value must be zero or greater"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _checksum_list(value: str) -> frozenset[str]:
    return frozenset(
        Web3.to_checksum_address(item.strip()) for item in value.split(",") if item.strip()
    )


def _token_symbol_list(value: str) -> tuple[str, ...]:
    symbols = tuple(item.strip() for item in value.split(",") if item.strip())
    if len(symbols) < MIN_TOKEN_SYMBOLS:
        msg = "at least two token symbols are required"
        raise argparse.ArgumentTypeError(msg)
    return symbols


def _token_override(value: str) -> tuple[str, str]:
    if "=" not in value:
        msg = "token override must use SYMBOL=0xAddress"
        raise argparse.ArgumentTypeError(msg)
    symbol, address = value.split("=", 1)
    symbol = symbol.strip()
    if not symbol:
        msg = "token symbol is required"
        raise argparse.ArgumentTypeError(msg)
    return symbol, Web3.to_checksum_address(address.strip())


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safe dry-run Curve stablecoin monitor.")
    parser.add_argument("--chain-id", type=_positive_int, default=DEFAULT_CHAIN_ID)
    parser.add_argument("--rpc-url", default=None, help=f"Defaults to ${DEFAULT_RPC_ENV_VAR}.")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--amount-in", type=_positive_decimal, default=Decimal(1))
    parser.add_argument("--threshold", type=_positive_decimal, default=Decimal("1.0001"))
    parser.add_argument("--interval", type=_positive_decimal, default=Decimal(15))
    parser.add_argument("--iterations", type=_positive_int, default=None)
    parser.add_argument("--slippage-bps", type=_non_negative_int, default=25)
    parser.add_argument("--max-slippage-bps", type=_non_negative_int, default=100)
    parser.add_argument("--gas-estimate-wei", type=_non_negative_int, default=0)
    parser.add_argument("--max-gas-wei", type=_non_negative_int, default=0)
    parser.add_argument("--gas-cost-token-raw", type=_non_negative_int, default=0)
    parser.add_argument("--flash-loan-fee-bps", type=_non_negative_int, default=5)
    parser.add_argument("--min-net-profit-raw", type=_non_negative_int, default=1)
    parser.add_argument("--max-pools", type=_positive_int, default=6)
    parser.add_argument("--max-stale-blocks", type=_non_negative_int, default=2)
    parser.add_argument("--mode", choices=("dry-run", "fork"), default=DEFAULT_MODE)
    parser.add_argument("--kill-switch", action="store_true")
    parser.add_argument(
        "--kill-switch-file",
        type=Path,
        default=None,
        help="If this file exists, the monitor records a stopped event and skips scanning.",
    )
    parser.add_argument(
        "--tokens",
        type=_token_symbol_list,
        default=None,
        help="Comma-separated stablecoin symbols to scan.",
    )
    parser.add_argument(
        "--token",
        action="append",
        type=_token_override,
        default=[],
        help="Extra token as SYMBOL=0xAddress. Repeatable.",
    )
    parser.add_argument(
        "--curve-api-tokens",
        choices=("off", "stable", "all"),
        default="off",
        help="Load token symbols from Curve API. 'all' includes ERC-20 BTC/LST/etc assets.",
    )
    parser.add_argument("--curve-api-url", default=CURVE_MAIN_POOLS_API_URL)
    parser.add_argument(
        "--allowed-pools",
        type=_checksum_list,
        default=frozenset(),
        help="Comma-separated pool allowlist. Empty means discovered Curve pools are allowed.",
    )
    parser.add_argument(
        "--blocked-pools",
        type=_checksum_list,
        default=frozenset(),
        help="Comma-separated pool blocklist. Any route using one is rejected before simulation.",
    )
    parser.add_argument("--telegram-token", default=None, help="Defaults to $TELEGRAM_BOT_TOKEN.")
    parser.add_argument("--telegram-chat-id", default=None, help="Defaults to $TELEGRAM_CHAT_ID.")
    parser.add_argument(
        "--simulate-candidates",
        action="store_true",
        help=(
            "Replay emitted candidates against the current fork block and persist simulation "
            "records."
        ),
    )
    parser.add_argument(
        "--telegram-report-rejections",
        action="store_true",
        help="Also send rejected candidates. Accepted candidates are always reported.",
    )
    parser.add_argument(
        "--run-passed-simulations",
        action="store_true",
        help="Run the fork-only transaction runner after accepted fork simulations.",
    )
    parser.add_argument(
        "--runner-broadcast-to-fork",
        action="store_true",
        help="Allow the transaction runner to broadcast to the localhost fork.",
    )
    parser.add_argument(
        "--runner-flash-loan-provider",
        choices=("fork-pool", "aave-v3"),
        default="fork-pool",
    )
    parser.add_argument("--runner-max-retries", type=_non_negative_int, default=0)
    parser.add_argument("--runner-retry-delay", type=_non_negative_float, default=1.0)
    parser.add_argument("--runner-max-gas-price-wei", type=_non_negative_int, default=0)
    parser.add_argument("--runner-artifact-path", type=Path, default=None)
    parser.add_argument("--runner-pool-artifact-path", type=Path, default=None)
    parser.add_argument(
        "--runner-aave-pool-addresses-provider",
        default=DEFAULT_AAVE_V3_POOL_ADDRESSES_PROVIDER,
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_arg_parser()
    namespace = parser.parse_args(argv)
    namespace.rpc_url = namespace.rpc_url or os.environ.get(DEFAULT_RPC_ENV_VAR)
    if not namespace.rpc_url:
        parser.error(f"--rpc-url is required unless {DEFAULT_RPC_ENV_VAR} is set")
    namespace.telegram_token = namespace.telegram_token or os.environ.get("TELEGRAM_BOT_TOKEN")
    namespace.telegram_chat_id = namespace.telegram_chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    return namespace


def build_config(namespace: argparse.Namespace) -> StablecoinMonitorConfig:
    token_map = build_token_map(namespace)
    token_symbols = namespace.tokens or tuple(token_map)
    unknown_symbols = tuple(symbol for symbol in token_symbols if symbol not in token_map)
    if unknown_symbols:
        msg = f"unknown token symbol(s): {', '.join(unknown_symbols)}"
        raise ValueError(msg)
    return StablecoinMonitorConfig(
        chain_id=namespace.chain_id,
        rpc_url=namespace.rpc_url,
        db_path=namespace.db_path,
        amount_in=namespace.amount_in,
        threshold=namespace.threshold,
        slippage_bps=namespace.slippage_bps,
        max_slippage_bps=namespace.max_slippage_bps,
        gas_estimate_wei=namespace.gas_estimate_wei,
        max_gas_wei=namespace.max_gas_wei,
        gas_cost_token_raw=namespace.gas_cost_token_raw,
        flash_loan_fee_bps=namespace.flash_loan_fee_bps,
        min_net_profit_raw=namespace.min_net_profit_raw,
        max_pools=namespace.max_pools,
        max_stale_blocks=namespace.max_stale_blocks,
        mode=namespace.mode,
        dry_run=True,
        kill_switch_enabled=namespace.kill_switch,
        kill_switch_file=namespace.kill_switch_file,
        allowed_tokens={symbol: token_map[symbol] for symbol in token_symbols},
        allowed_pools=namespace.allowed_pools,
        blocked_pools=namespace.blocked_pools,
    )


def build_token_map(namespace: argparse.Namespace) -> dict[str, str]:
    token_map = dict(DEFAULT_STABLECOINS)
    if namespace.curve_api_tokens != "off":
        universe = load_curve_token_universe(
            profile=namespace.curve_api_tokens,
            url=namespace.curve_api_url,
        )
        token_map.update(universe.tokens)
    token_map.update(dict(namespace.token))
    return token_map


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        config = build_config(args)
        store = MonitorEventStore(config.db_path)
        store.initialize()
        reporter = TelegramReporter(bot_token=args.telegram_token, chat_id=args.telegram_chat_id)
        iteration = 0

        start_record = {
            "event": "curve_monitor_started",
            "mode": config.mode,
            "dry_run": config.dry_run,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "accepted": False,
            "reason": "started",
            "net_profit_raw": 0,
        }
        emit_json_record(start_record)
        store.save(start_record)
        reporter.send("[fork] Curve monitor started")

        while args.iterations is None or iteration < args.iterations:
            records = run_monitor_iteration(config, store=store, reporter=reporter)
            for record in records:
                emit_json_record(record)
                if args.telegram_report_rejections and not record.get("accepted"):
                    reporter.send(format_telegram_event(record))

            if args.simulate_candidates:
                run_candidate_simulations(
                    args=args,
                    config=config,
                    store=store,
                    reporter=reporter,
                    records=records,
                )

            iteration += 1
            if args.iterations is not None and iteration >= args.iterations:
                break
            time.sleep(float(args.interval))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI reports one structured failure
        emit_json_record(
            {
                "event": "curve_monitor_cli_error",
                "mode": DEFAULT_MODE,
                "dry_run": True,
                "accepted": False,
                "reason": "error",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "net_profit_raw": 0,
            },
            stream=sys.stderr,
        )
        return 1
    return 0


def emit_json_record(record: Mapping[str, object], *, stream: TextIO | None = None) -> None:
    output = stream or sys.stdout
    output.write(json.dumps(record, sort_keys=True) + "\n")
    output.flush()


def run_candidate_simulations(
    *,
    args: argparse.Namespace,
    config: StablecoinMonitorConfig,
    store: MonitorEventStore,
    reporter: TelegramReporter,
    records: Sequence[Mapping[str, object]],
) -> None:
    w3 = configure_web3(rpc_url=config.rpc_url, chain_id=config.chain_id)
    quoter = OnChainCurveRouteQuoter(w3=w3)
    current_block = w3.eth.block_number
    for record in records:
        if record.get("event") != "curve_monitor_candidate":
            continue
        simulation_record = simulate_candidate_record(
            record,
            config=config,
            quoter=quoter,
            current_block=current_block,
        )
        simulation_event_id = store.save(simulation_record)
        emit_json_record(simulation_record)
        handle_accepted_simulation(
            args=args,
            config=config,
            store=store,
            reporter=reporter,
            simulation_record=simulation_record,
            simulation_event_id=simulation_event_id,
        )


def handle_accepted_simulation(
    *,
    args: argparse.Namespace,
    config: StablecoinMonitorConfig,
    store: MonitorEventStore,
    reporter: TelegramReporter,
    simulation_record: Mapping[str, object],
    simulation_event_id: int,
) -> None:
    if not simulation_record.get("accepted"):
        return
    reporter.send(format_telegram_event(simulation_record))
    if not args.run_passed_simulations:
        return
    try:
        runner_record = run_transaction_runner_for_simulation(
            args=args,
            config=config,
            simulation_event_id=simulation_event_id,
        )
    except Exception as exc:  # noqa: BLE001 - persist runner failure
        runner_record = build_error_record(
            config=config,
            error=exc,
            context={
                "stage": "transaction_runner",
                "source_event_id": simulation_event_id,
            },
        )
        store.save(runner_record)
    emit_json_record(runner_record)
    if runner_record.get("accepted") or args.telegram_report_rejections:
        reporter.send(format_telegram_event(runner_record))


def run_transaction_runner_for_simulation(
    *,
    args: argparse.Namespace,
    config: StablecoinMonitorConfig,
    simulation_event_id: int,
    runner_module: object | None = None,
) -> dict[str, object]:
    runner_module = runner_module or _load_transaction_runner_module()
    flash_loan_provider = runner_module.FlashLoanProvider(args.runner_flash_loan_provider)
    return runner_module.run_transaction_runner(
        rpc_url=config.rpc_url,
        db_path=config.db_path,
        artifact_path=args.runner_artifact_path or runner_module.DEFAULT_ARTIFACT_PATH,
        pool_artifact_path=args.runner_pool_artifact_path
        or runner_module.DEFAULT_POOL_ARTIFACT_PATH,
        flash_loan_provider=flash_loan_provider,
        aave_pool_addresses_provider=Web3.to_checksum_address(
            args.runner_aave_pool_addresses_provider
        ),
        event_id=simulation_event_id,
        broadcast=args.runner_broadcast_to_fork,
        max_retries=args.runner_max_retries,
        retry_delay=args.runner_retry_delay,
        max_gas_price_wei=args.runner_max_gas_price_wei,
    )


def _load_transaction_runner_module() -> object:
    try:
        return importlib.import_module("curve_transaction_runner")
    except ModuleNotFoundError:
        return importlib.import_module("scripts.curve_transaction_runner")


if __name__ == "__main__":
    raise SystemExit(main())
