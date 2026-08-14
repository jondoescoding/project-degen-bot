#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from curve_executor_fork_smoke import (
    AAVE_V3_ETHEREUM_POOL_ADDRESSES_PROVIDER,
    DEFAULT_ARTIFACT_PATH,
    DEFAULT_DB_PATH,
    DEFAULT_POOL_ARTIFACT_PATH,
    DEFAULT_RPC_URL,
    FlashLoanProvider,
    run_fork_smoke,
)
from web3 import HTTPProvider, Web3

from degenbot.curve.transaction_runner import (
    CurveTransactionRunnerError,
    build_attempt_record,
    load_runner_candidate,
    require_local_fork_rpc,
    save_attempt_record,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fork-only Curve transaction runner for simulation-passed candidates.",
    )
    parser.add_argument("--rpc-url", default=DEFAULT_RPC_URL)
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--artifact-path", type=Path, default=DEFAULT_ARTIFACT_PATH)
    parser.add_argument("--pool-artifact-path", type=Path, default=DEFAULT_POOL_ARTIFACT_PATH)
    parser.add_argument(
        "--flash-loan-provider",
        choices=[provider.value for provider in FlashLoanProvider],
        default=FlashLoanProvider.FORK_POOL.value,
    )
    parser.add_argument(
        "--aave-pool-addresses-provider",
        default=AAVE_V3_ETHEREUM_POOL_ADDRESSES_PROVIDER,
    )
    parser.add_argument("--event-id", type=int, default=None)
    parser.add_argument("--broadcast-to-fork", action="store_true")
    parser.add_argument("--max-retries", type=_non_negative_int, default=0)
    parser.add_argument("--retry-delay", type=_non_negative_float, default=1.0)
    parser.add_argument("--max-gas-price-wei", type=_non_negative_int, default=0)
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    try:
        record = run_transaction_runner(
            rpc_url=args.rpc_url,
            db_path=args.db_path,
            artifact_path=args.artifact_path,
            pool_artifact_path=args.pool_artifact_path,
            flash_loan_provider=FlashLoanProvider(args.flash_loan_provider),
            aave_pool_addresses_provider=Web3.to_checksum_address(
                args.aave_pool_addresses_provider
            ),
            event_id=args.event_id,
            broadcast=args.broadcast_to_fork,
            max_retries=args.max_retries,
            retry_delay=args.retry_delay,
            max_gas_price_wei=args.max_gas_price_wei,
        )
    except CurveTransactionRunnerError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    sys.stdout.write(json.dumps(record, sort_keys=True) + "\n")
    return 0


def run_transaction_runner(
    *,
    rpc_url: str,
    db_path: Path,
    artifact_path: Path,
    pool_artifact_path: Path,
    flash_loan_provider: FlashLoanProvider,
    aave_pool_addresses_provider: str,
    event_id: int | None,
    broadcast: bool,
    max_retries: int,
    retry_delay: float,
    max_gas_price_wei: int,
) -> dict[str, object]:
    require_local_fork_rpc(rpc_url)
    source = load_runner_candidate(db_path=db_path, event_id=event_id)
    w3 = Web3(HTTPProvider(rpc_url))
    if not w3.is_connected():
        msg = f"could not connect to RPC: {rpc_url}"
        raise CurveTransactionRunnerError(msg)

    accounts = w3.eth.accounts
    caller = Web3.to_checksum_address(accounts[0]) if accounts else None
    nonce_before = w3.eth.get_transaction_count(caller) if caller else None
    gas_price_wei = int(w3.eth.gas_price)
    if max_gas_price_wei > 0 and gas_price_wei > max_gas_price_wei:
        record = build_attempt_record(
            source_event_id=source.event_id,
            source_record=source.record,
            runner_status="gas_price_above_limit",
            runner_reason=f"{gas_price_wei}>{max_gas_price_wei}",
            runner_result=None,
            broadcast=broadcast,
            attempt_count=0,
            max_retries=max_retries,
            caller=caller,
            nonce_before=nonce_before,
            nonce_after=nonce_before,
            gas_price_wei=gas_price_wei,
            max_gas_price_wei=max_gas_price_wei,
        )
        save_attempt_record(db_path=db_path, record=record)
        return record

    attempts_allowed = max_retries + 1
    last_error: Exception | None = None
    for attempt_number in range(1, attempts_allowed + 1):
        try:
            smoke_result = run_fork_smoke(
                rpc_url=rpc_url,
                db_path=db_path,
                artifact_path=artifact_path,
                pool_artifact_path=pool_artifact_path,
                flash_loan_provider=flash_loan_provider,
                aave_pool_addresses_provider=aave_pool_addresses_provider,
                event_id=source.event_id,
                broadcast=broadcast,
            )
        except Exception as exc:  # noqa: BLE001 - record and retry fork-runner failures
            last_error = exc
            if attempt_number < attempts_allowed:
                time.sleep(retry_delay)
        else:
            nonce_after = w3.eth.get_transaction_count(caller) if caller else None
            record = build_attempt_record(
                source_event_id=source.event_id,
                source_record=source.record,
                runner_status=smoke_result.status,
                runner_reason=smoke_result.reason,
                runner_result=smoke_result.to_record(),
                broadcast=broadcast,
                attempt_count=attempt_number,
                max_retries=max_retries,
                caller=caller,
                nonce_before=nonce_before,
                nonce_after=nonce_after,
                gas_price_wei=gas_price_wei,
                max_gas_price_wei=max_gas_price_wei,
            )
            save_attempt_record(db_path=db_path, record=record)
            return record

    assert last_error is not None
    nonce_after = w3.eth.get_transaction_count(caller) if caller else None
    record = build_attempt_record(
        source_event_id=source.event_id,
        source_record=source.record,
        runner_status="runner_error",
        runner_reason=f"{type(last_error).__name__}: {last_error}",
        runner_result=None,
        broadcast=broadcast,
        attempt_count=attempts_allowed,
        max_retries=max_retries,
        caller=caller,
        nonce_before=nonce_before,
        nonce_after=nonce_after,
        gas_price_wei=gas_price_wei,
        max_gas_price_wei=max_gas_price_wei,
    )
    save_attempt_record(db_path=db_path, record=record)
    return record


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        msg = "value must be zero or greater"
        raise argparse.ArgumentTypeError(msg)
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        msg = "value must be zero or greater"
        raise argparse.ArgumentTypeError(msg)
    return parsed


if __name__ == "__main__":
    raise SystemExit(main())
