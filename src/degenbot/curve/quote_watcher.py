from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from web3 import HTTPProvider, Web3

from degenbot.connection import set_web3
from degenbot.curve.curve_stableswap_liquidity_pool import CurveStableswapPool
from degenbot.curve.stableswap_ng import OnChainStableswapNgQuoter
from degenbot.erc20 import Erc20Token

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

DEFAULT_CHAIN_ID = 1
DEFAULT_RPC_ENV_VAR = "ETH_RPC_URL"
DEFAULT_POOL_ADDRESS = Web3.to_checksum_address("0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7")
DEFAULT_TOKEN_IN_ADDRESS = Web3.to_checksum_address("0x6B175474E89094C44Da98b954EedeAC495271d0F")
DEFAULT_TOKEN_OUT_ADDRESS = Web3.to_checksum_address("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")
DEFAULT_AMOUNT_IN = Decimal(1)
DEFAULT_INTERVAL_SECONDS = Decimal(15)
DEFAULT_THRESHOLD = Decimal("1.01")


class QuoteSource(StrEnum):
    DEGENBOT = "degenbot"
    WEB3 = "web3"


@dataclass(frozen=True, slots=True)
class CurveQuoteWatcherConfig:
    chain_id: int
    rpc_url: str
    pool_address: str
    token_in_address: str
    token_out_address: str
    amount_in: Decimal
    interval_seconds: Decimal
    threshold: Decimal
    quote_source: QuoteSource
    coin_index_in: int
    coin_index_out: int
    iterations: int | None


@dataclass(frozen=True, slots=True)
class ThresholdStatus:
    quote_rate: Decimal
    threshold: Decimal
    threshold_crossed: bool
    threshold_delta: Decimal


@dataclass(frozen=True, slots=True)
class TokenSnapshot:
    address: str
    symbol: str
    decimals: int


@dataclass(slots=True)
class WatcherRuntime:
    w3: Web3
    token_in: Erc20Token
    token_out: Erc20Token
    token_in_snapshot: TokenSnapshot
    token_out_snapshot: TokenSnapshot
    amount_in_raw: int
    pool: CurveStableswapPool | None
    stableswap_ng_quoter: OnChainStableswapNgQuoter | None


def _parse_decimal(value: str, *, argument_name: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        msg = f"{argument_name} must be a decimal value"
        raise argparse.ArgumentTypeError(msg) from exc

    if not parsed.is_finite() or parsed <= 0:
        msg = f"{argument_name} must be greater than zero"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _positive_decimal_argument(argument_name: str) -> Callable[[str], Decimal]:
    def parse(value: str) -> Decimal:
        return _parse_decimal(value, argument_name=argument_name)

    return parse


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


def _checksum_address(value: str) -> str:
    try:
        return Web3.to_checksum_address(value)
    except ValueError as exc:
        msg = f"invalid EVM address: {value}"
        raise argparse.ArgumentTypeError(msg) from exc


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Dry-run Curve two-token quote watcher.",
    )
    parser.add_argument(
        "--chain-id",
        type=_positive_int,
        default=DEFAULT_CHAIN_ID,
        help="Expected chain ID for the RPC endpoint.",
    )
    parser.add_argument(
        "--rpc-url",
        default=None,
        help=f"HTTP RPC URL. Defaults to ${DEFAULT_RPC_ENV_VAR}.",
    )
    parser.add_argument(
        "--pool",
        type=_checksum_address,
        default=DEFAULT_POOL_ADDRESS,
        dest="pool_address",
        help="Curve pool address to quote against.",
    )
    parser.add_argument(
        "--token-in",
        type=_checksum_address,
        default=DEFAULT_TOKEN_IN_ADDRESS,
        dest="token_in_address",
        help="Input ERC-20 token address.",
    )
    parser.add_argument(
        "--token-out",
        type=_checksum_address,
        default=DEFAULT_TOKEN_OUT_ADDRESS,
        dest="token_out_address",
        help="Output ERC-20 token address.",
    )
    parser.add_argument(
        "--amount-in",
        type=_positive_decimal_argument("amount-in"),
        default=DEFAULT_AMOUNT_IN,
        help="Human input token amount, e.g. 1 for one DAI.",
    )
    parser.add_argument(
        "--interval",
        type=_positive_decimal_argument("interval"),
        default=DEFAULT_INTERVAL_SECONDS,
        dest="interval_seconds",
        help="Seconds to wait between quote attempts.",
    )
    parser.add_argument(
        "--threshold",
        type=_positive_decimal_argument("threshold"),
        default=DEFAULT_THRESHOLD,
        help="Trigger ratio: output-token units per input-token unit.",
    )
    parser.add_argument(
        "--quote-source",
        choices=[source.value for source in QuoteSource],
        default=QuoteSource.DEGENBOT.value,
        help="Quote with degenbot Curve wrapper or a direct Web3 get_dy call.",
    )
    parser.add_argument(
        "--coin-index-in",
        type=_non_negative_int,
        default=0,
        help="Curve coin index for the input token.",
    )
    parser.add_argument(
        "--coin-index-out",
        type=_non_negative_int,
        default=1,
        help="Curve coin index for the output token.",
    )
    parser.add_argument(
        "--iterations",
        type=_positive_int,
        default=None,
        help="Number of quote iterations before exiting. Omit to run continuously.",
    )
    return parser


def parse_watcher_args(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> CurveQuoteWatcherConfig:
    parser = build_arg_parser()
    namespace = parser.parse_args(argv)
    env_map = os.environ if env is None else env
    rpc_url = namespace.rpc_url or env_map.get(DEFAULT_RPC_ENV_VAR)
    if not rpc_url:
        parser.error(f"--rpc-url is required unless {DEFAULT_RPC_ENV_VAR} is set")

    return CurveQuoteWatcherConfig(
        chain_id=namespace.chain_id,
        rpc_url=rpc_url,
        pool_address=namespace.pool_address,
        token_in_address=namespace.token_in_address,
        token_out_address=namespace.token_out_address,
        amount_in=namespace.amount_in,
        interval_seconds=namespace.interval_seconds,
        threshold=namespace.threshold,
        quote_source=QuoteSource(namespace.quote_source),
        coin_index_in=namespace.coin_index_in,
        coin_index_out=namespace.coin_index_out,
        iterations=namespace.iterations,
    )


def parse_token_quantity(human_amount: str | Decimal, decimals: int) -> int:
    if decimals < 0:
        msg = "token decimals must be zero or greater"
        raise ValueError(msg)

    amount = human_amount if isinstance(human_amount, Decimal) else Decimal(str(human_amount))
    if not amount.is_finite() or amount <= 0:
        msg = "token amount must be greater than zero"
        raise ValueError(msg)

    scale = Decimal(10) ** decimals
    raw_decimal = amount * scale
    raw_quantity = raw_decimal.to_integral_value(rounding=ROUND_DOWN)

    if raw_decimal != raw_quantity:
        if raw_decimal < 1:
            msg = "token amount is smaller than one raw unit"
            raise ValueError(msg)
        msg = "token amount has more decimal places than the token supports"
        raise ValueError(msg)
    if raw_quantity <= 0:
        msg = "token amount is smaller than one raw unit"
        raise ValueError(msg)
    return int(raw_quantity)


def calculate_quote_rate(
    *,
    amount_in_raw: int,
    amount_in_decimals: int,
    amount_out_raw: int,
    amount_out_decimals: int,
) -> Decimal:
    amount_in = Decimal(amount_in_raw) / (Decimal(10) ** amount_in_decimals)
    amount_out = Decimal(amount_out_raw) / (Decimal(10) ** amount_out_decimals)
    if amount_in <= 0:
        msg = "amount_in_raw must be greater than zero"
        raise ValueError(msg)
    return amount_out / amount_in


def evaluate_threshold(*, quote_rate: Decimal, threshold: Decimal) -> ThresholdStatus:
    threshold_delta = quote_rate - threshold
    return ThresholdStatus(
        quote_rate=quote_rate,
        threshold=threshold,
        threshold_crossed=quote_rate >= threshold,
        threshold_delta=threshold_delta,
    )


def configure_web3(*, rpc_url: str, chain_id: int) -> Web3:
    w3 = Web3(HTTPProvider(rpc_url))
    set_web3(w3)

    observed_chain_id = w3.eth.chain_id
    if observed_chain_id != chain_id:
        msg = f"RPC endpoint reports chain_id={observed_chain_id}, expected {chain_id}"
        raise ValueError(msg)
    return w3


def build_runtime(config: CurveQuoteWatcherConfig) -> WatcherRuntime:
    w3 = configure_web3(rpc_url=config.rpc_url, chain_id=config.chain_id)
    token_in = Erc20Token(config.token_in_address, chain_id=config.chain_id, silent=True)
    token_out = Erc20Token(config.token_out_address, chain_id=config.chain_id, silent=True)
    token_in_snapshot = TokenSnapshot(
        address=token_in.address,
        symbol=token_in.symbol,
        decimals=token_in.decimals,
    )
    token_out_snapshot = TokenSnapshot(
        address=token_out.address,
        symbol=token_out.symbol,
        decimals=token_out.decimals,
    )
    amount_in_raw = parse_token_quantity(config.amount_in, token_in.decimals)

    pool = None
    stableswap_ng_quoter = None
    if config.quote_source is QuoteSource.DEGENBOT:
        pool = CurveStableswapPool(
            address=config.pool_address,
            chain_id=config.chain_id,
            silent=True,
        )
    else:
        stableswap_ng_quoter = OnChainStableswapNgQuoter.from_web3(
            w3=w3,
            pool_address=config.pool_address,
        )

    return WatcherRuntime(
        w3=w3,
        token_in=token_in,
        token_out=token_out,
        token_in_snapshot=token_in_snapshot,
        token_out_snapshot=token_out_snapshot,
        amount_in_raw=amount_in_raw,
        pool=pool,
        stableswap_ng_quoter=stableswap_ng_quoter,
    )


def _quote_with_degenbot(runtime: WatcherRuntime) -> tuple[int, int]:
    if runtime.pool is None:
        msg = "degenbot quote source requires a CurveStableswapPool"
        raise ValueError(msg)

    runtime.pool.auto_update()
    amount_out_raw = runtime.pool.calculate_tokens_out_from_tokens_in(
        token_in=runtime.token_in,
        token_out=runtime.token_out,
        token_in_quantity=runtime.amount_in_raw,
    )
    return amount_out_raw, runtime.pool.update_block


def _quote_with_web3(config: CurveQuoteWatcherConfig, runtime: WatcherRuntime) -> tuple[int, int]:
    if runtime.stableswap_ng_quoter is None:
        msg = "web3 quote source requires a Stableswap-NG quoter"
        raise ValueError(msg)

    block_number = runtime.w3.eth.block_number
    quote = runtime.stableswap_ng_quoter.quote_exact_input(
        coin_index_in=config.coin_index_in,
        coin_index_out=config.coin_index_out,
        amount_in=runtime.amount_in_raw,
        block_identifier=block_number,
    )
    return quote.amount_out, block_number


def format_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f")


def build_quote_record(
    config: CurveQuoteWatcherConfig,
    runtime: WatcherRuntime,
    *,
    amount_out_raw: int,
    block_number: int,
) -> dict[str, Any]:
    quote_rate = calculate_quote_rate(
        amount_in_raw=runtime.amount_in_raw,
        amount_in_decimals=runtime.token_in_snapshot.decimals,
        amount_out_raw=amount_out_raw,
        amount_out_decimals=runtime.token_out_snapshot.decimals,
    )
    threshold_status = evaluate_threshold(quote_rate=quote_rate, threshold=config.threshold)

    amount_out = Decimal(amount_out_raw) / (Decimal(10) ** runtime.token_out_snapshot.decimals)

    return {
        "event": "curve_quote",
        "dry_run": True,
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "chain_id": config.chain_id,
        "block_number": block_number,
        "pool_address": config.pool_address,
        "quote_source": config.quote_source.value,
        "quote_path": {
            "coin_index_in": config.coin_index_in,
            "coin_index_out": config.coin_index_out,
        },
        "token_in": {
            "address": runtime.token_in_snapshot.address,
            "symbol": runtime.token_in_snapshot.symbol,
            "decimals": runtime.token_in_snapshot.decimals,
        },
        "token_out": {
            "address": runtime.token_out_snapshot.address,
            "symbol": runtime.token_out_snapshot.symbol,
            "decimals": runtime.token_out_snapshot.decimals,
        },
        "amount_in": format_decimal(config.amount_in),
        "amount_in_raw": runtime.amount_in_raw,
        "amount_out": format_decimal(amount_out),
        "amount_out_raw": amount_out_raw,
        "quote_rate": format_decimal(quote_rate),
        "threshold": format_decimal(threshold_status.threshold),
        "threshold_crossed": threshold_status.threshold_crossed,
        "threshold_delta": format_decimal(threshold_status.threshold_delta),
        "threshold_status": "crossed" if threshold_status.threshold_crossed else "below",
    }


def quote_once(
    config: CurveQuoteWatcherConfig,
    runtime: WatcherRuntime,
) -> dict[str, Any]:
    if config.quote_source is QuoteSource.DEGENBOT:
        amount_out_raw, block_number = _quote_with_degenbot(runtime)
    else:
        amount_out_raw, block_number = _quote_with_web3(config, runtime)

    return build_quote_record(
        config,
        runtime,
        amount_out_raw=amount_out_raw,
        block_number=block_number,
    )


def run_watcher(config: CurveQuoteWatcherConfig) -> None:
    runtime = build_runtime(config)
    iteration = 0
    while config.iterations is None or iteration < config.iterations:
        record = quote_once(config, runtime)
        print(json.dumps(record, sort_keys=True), flush=True)  # noqa: T201
        iteration += 1
        if config.iterations is not None and iteration >= config.iterations:
            break
        time.sleep(float(config.interval_seconds))


def main(argv: Sequence[str] | None = None) -> int:
    try:
        config = parse_watcher_args(argv)
        run_watcher(config)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI should emit one structured failure
        error_record = {
            "event": "curve_quote_error",
            "dry_run": True,
            "timestamp": datetime.now(tz=UTC).isoformat(),
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        print(json.dumps(error_record, sort_keys=True), file=sys.stderr)  # noqa: T201
        return 1
    return 0
