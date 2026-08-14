from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from eth_utils import keccak
from hexbytes import HexBytes
from web3 import HTTPProvider, Web3
from web3.exceptions import ContractLogicError

if TYPE_CHECKING:
    from web3.contract import Contract

DEFAULT_RPC_URL = "http://127.0.0.1:8545"
DEFAULT_DB_PATH = Path("/root/.config/degenbot/curve_monitor.db")
DEFAULT_ARTIFACT_PATH = Path(
    "/opt/project-degen-bot/tests/curve/contracts/out/"
    "CurveStableArbExecutor.sol/CurveStableArbExecutor.json"
)
DEFAULT_POOL_ARTIFACT_PATH = Path(
    "/opt/project-degen-bot/tests/curve/contracts/out/ForkFlashLoanPool.sol/ForkFlashLoanPool.json"
)
AAVE_V3_ETHEREUM_POOL_ADDRESSES_PROVIDER = Web3.to_checksum_address(
    "0x2f39d218133AFaB8F2B819B1066c7E434Ad94E9e"
)
DAI = Web3.to_checksum_address("0x6B175474E89094C44Da98b954EedeAC495271d0F")
USDC = Web3.to_checksum_address("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48")
WBTC = Web3.to_checksum_address("0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599")
THREE_POOL = Web3.to_checksum_address("0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7")
DEFAULT_FUNDING_HOLDERS = {
    DAI: THREE_POOL,
    USDC: THREE_POOL,
}
DEFAULT_BALANCE_STORAGE_SLOTS = {
    WBTC: 0,
}
ERC20_ABI: list[dict[str, object]] = [
    {
        "name": "balanceOf",
        "type": "function",
        "stateMutability": "view",
        "inputs": [{"name": "account", "type": "address"}],
        "outputs": [{"name": "balance", "type": "uint256"}],
    },
    {
        "name": "transfer",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "to", "type": "address"},
            {"name": "amount", "type": "uint256"},
        ],
        "outputs": [{"name": "success", "type": "bool"}],
    },
]
AAVE_POOL_ADDRESSES_PROVIDER_ABI: list[dict[str, object]] = [
    {
        "name": "getPool",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "pool", "type": "address"}],
    }
]


class FlashLoanProvider(StrEnum):
    FORK_POOL = "fork-pool"
    AAVE_V3 = "aave-v3"


@dataclass(frozen=True, slots=True)
class ForkSmokeResult:
    status: str
    reason: str
    executor: str
    pool: str
    flash_loan_provider: str
    asset: str
    amount: int
    source_event_id: int
    route: list[dict[str, object]]
    broadcast: bool
    transaction_hash: str | None = None
    receipt_status: int | None = None
    preflight_reason: str | None = None

    def to_record(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reason": self.reason,
            "executor": self.executor,
            "pool": self.pool,
            "flash_loan_provider": self.flash_loan_provider,
            "asset": self.asset,
            "amount": self.amount,
            "source_event_id": self.source_event_id,
            "route": self.route,
            "broadcast": self.broadcast,
            "transaction_hash": self.transaction_hash,
            "receipt_status": self.receipt_status,
            "preflight_reason": self.preflight_reason,
        }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fork-only smoke test for generated Curve executor calldata.",
    )
    parser.add_argument("--rpc-url", default=DEFAULT_RPC_URL)
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--artifact-path", type=Path, default=DEFAULT_ARTIFACT_PATH)
    parser.add_argument("--pool-artifact-path", type=Path, default=DEFAULT_POOL_ARTIFACT_PATH)
    parser.add_argument(
        "--flash-loan-provider",
        choices=[provider.value for provider in FlashLoanProvider],
        default=FlashLoanProvider.FORK_POOL.value,
        help="Flash-loan provider to use on the fork.",
    )
    parser.add_argument(
        "--aave-pool-addresses-provider",
        default=AAVE_V3_ETHEREUM_POOL_ADDRESSES_PROVIDER,
        help="Aave V3 PoolAddressesProvider. Used only with --flash-loan-provider aave-v3.",
    )
    parser.add_argument("--event-id", type=int, default=None)
    parser.add_argument(
        "--broadcast",
        action="store_true",
        help="Send executeFlashLoan as a real transaction to a local fork after preflight.",
    )
    return parser


def main() -> None:
    args = build_arg_parser().parse_args()
    result = run_fork_smoke(
        rpc_url=args.rpc_url,
        db_path=args.db_path,
        artifact_path=args.artifact_path,
        pool_artifact_path=args.pool_artifact_path,
        flash_loan_provider=FlashLoanProvider(args.flash_loan_provider),
        aave_pool_addresses_provider=Web3.to_checksum_address(args.aave_pool_addresses_provider),
        event_id=args.event_id,
        broadcast=args.broadcast,
    )
    sys.stdout.write(json.dumps(result.to_record(), sort_keys=True) + "\n")


def _require_local_rpc(rpc_url: str) -> None:
    parsed = urlparse(rpc_url)
    if parsed.scheme not in {"http", "https"}:
        msg = f"broadcast RPC must be HTTP(S), got: {rpc_url}"
        raise RuntimeError(msg)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        msg = "broadcast mode is fork-only and requires a localhost RPC URL"
        raise RuntimeError(msg)


def run_fork_smoke(
    *,
    rpc_url: str,
    db_path: Path,
    artifact_path: Path,
    pool_artifact_path: Path,
    flash_loan_provider: FlashLoanProvider,
    aave_pool_addresses_provider: str,
    event_id: int | None,
    broadcast: bool,
) -> ForkSmokeResult:
    if broadcast:
        _require_local_rpc(rpc_url)
    w3 = Web3(HTTPProvider(rpc_url))
    if not w3.is_connected():
        msg = f"could not connect to RPC: {rpc_url}"
        raise RuntimeError(msg)
    accounts = w3.eth.accounts
    if not accounts:
        msg = "RPC returned no unlocked accounts"
        raise RuntimeError(msg)
    caller = Web3.to_checksum_address(accounts[0])

    source_event_id, candidate = _load_candidate(db_path=db_path, event_id=event_id)
    swap_calls = candidate.get("executor_swap_calls", [])
    if not swap_calls:
        msg = "candidate has no executor_swap_calls"
        raise RuntimeError(msg)

    first_call = swap_calls[0]
    asset = Web3.to_checksum_address(str(first_call["approval_token"]))
    amount = int(first_call["approval_amount"])
    pool_address = _resolve_flash_loan_pool(
        w3=w3,
        caller=caller,
        provider=flash_loan_provider,
        pool_artifact_path=pool_artifact_path,
        aave_pool_addresses_provider=aave_pool_addresses_provider,
        asset=asset,
        amount=amount,
        fallback_funding_holder=str(first_call["target"]),
    )
    artifact = _load_executor_artifact(artifact_path)
    executor = _deploy_executor(
        w3=w3,
        caller=caller,
        artifact=artifact,
        pool_address=pool_address,
        max_trade_size=max(amount * 2, amount + 1),
    )
    _allow_tokens_and_targets(w3=w3, executor=executor, caller=caller, swap_calls=swap_calls)

    params = (
        [_swap_call_tuple(call) for call in swap_calls],
        asset,
        0,
        int(time.time()) + 300,
    )

    preflight_status, preflight_reason = _preflight_execute_flash_loan(
        executor=executor,
        caller=caller,
        asset=asset,
        amount=amount,
        params=params,
    )
    if broadcast:
        if preflight_status == "reverted_before_profit_check":
            return ForkSmokeResult(
                status="not_broadcast_preflight_failed",
                reason=preflight_reason,
                executor=executor.address,
                pool=pool_address,
                flash_loan_provider=flash_loan_provider.value,
                asset=asset,
                amount=amount,
                source_event_id=source_event_id,
                route=list(candidate.get("route", [])),
                broadcast=True,
                preflight_reason=preflight_reason,
            )
        tx_hash = executor.functions.executeFlashLoan(
            asset,
            amount,
            params,
        ).transact({"from": caller, "gas": 5_000_000})
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
        status = (
            "broadcast_confirmed" if int(receipt.status) == 1 else "broadcast_reverted_fail_closed"
        )
        return ForkSmokeResult(
            status=status,
            reason=preflight_reason,
            executor=executor.address,
            pool=pool_address,
            flash_loan_provider=flash_loan_provider.value,
            asset=asset,
            amount=amount,
            source_event_id=source_event_id,
            route=list(candidate.get("route", [])),
            broadcast=True,
            transaction_hash=tx_hash.to_0x_hex(),
            receipt_status=int(receipt.status),
            preflight_reason=preflight_reason,
        )

    return ForkSmokeResult(
        status=preflight_status,
        reason=preflight_reason,
        executor=executor.address,
        pool=pool_address,
        flash_loan_provider=flash_loan_provider.value,
        asset=asset,
        amount=amount,
        source_event_id=source_event_id,
        route=list(candidate.get("route", [])),
        broadcast=False,
        preflight_reason=preflight_reason,
    )


def _preflight_execute_flash_loan(
    *,
    executor: Contract,
    caller: str,
    asset: str,
    amount: int,
    params: tuple[list[tuple[str, bytes, int, str, str, int]], str, int, int],
) -> tuple[str, str]:
    try:
        executor.functions.executeFlashLoan(
            asset,
            amount,
            params,
        ).call({"from": caller, "gas": 5_000_000})
    except (ContractLogicError, ValueError) as exc:
        reason = _classify_revert(exc)
        if reason == "ProfitBelowMinimum":
            return "fail_closed_at_profit_check", reason
        return "reverted_before_profit_check", reason
    return "execution_passed", "no_revert"


def _resolve_flash_loan_pool(
    *,
    w3: Web3,
    caller: str,
    provider: FlashLoanProvider,
    pool_artifact_path: Path,
    aave_pool_addresses_provider: str,
    asset: str,
    amount: int,
    fallback_funding_holder: str,
) -> str:
    if provider == FlashLoanProvider.FORK_POOL:
        pool_artifact = _load_contract_artifact(pool_artifact_path)
        pool = _deploy_flash_loan_pool(w3=w3, caller=caller, artifact=pool_artifact, premium=0)
        if asset in DEFAULT_BALANCE_STORAGE_SLOTS:
            _fund_executor_by_storage_override(
                w3=w3,
                token=asset,
                recipient=pool.address,
                amount=amount,
                balance_slot=DEFAULT_BALANCE_STORAGE_SLOTS[asset],
            )
        else:
            _fund_executor_from_holder(
                w3=w3,
                token=asset,
                holder=_funding_holder_for_asset(asset, fallback=fallback_funding_holder),
                recipient=pool.address,
                amount=amount,
            )
        return Web3.to_checksum_address(pool.address)
    if provider == FlashLoanProvider.AAVE_V3:
        return _resolve_aave_v3_pool(
            w3=w3,
            pool_addresses_provider=aave_pool_addresses_provider,
        )
    msg = f"unsupported flash loan provider: {provider}"
    raise RuntimeError(msg)


def _resolve_aave_v3_pool(*, w3: Web3, pool_addresses_provider: str) -> str:
    provider_contract = w3.eth.contract(
        address=Web3.to_checksum_address(pool_addresses_provider),
        abi=AAVE_POOL_ADDRESSES_PROVIDER_ABI,
    )
    pool_address = Web3.to_checksum_address(provider_contract.functions.getPool().call())
    if int(pool_address, 16) == 0:
        msg = f"Aave PoolAddressesProvider returned zero pool: {pool_addresses_provider}"
        raise RuntimeError(msg)
    return pool_address


def _load_candidate(*, db_path: Path, event_id: int | None) -> tuple[int, dict[str, object]]:
    with sqlite3.connect(db_path) as connection:
        if event_id is None:
            row = connection.execute(
                """
                SELECT id, payload_json
                FROM curve_monitor_events
                WHERE event_type = 'curve_fork_simulation'
                  AND json_extract(payload_json, '$.executor_payload_supported') = 1
                  AND json_extract(payload_json, '$.executor_swap_calls[0].data')
                    IS NOT NULL
                  AND json_extract(payload_json, '$.executor_swap_calls[0].approval_token')
                    IS NOT NULL
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
        else:
            row = connection.execute(
                """
                SELECT id, payload_json
                FROM curve_monitor_events
                WHERE id = ?
                """,
                (event_id,),
            ).fetchone()
    if row is None:
        msg = "no fork simulation candidate with executor calls found"
        raise RuntimeError(msg)
    return int(row[0]), json.loads(row[1])


def _load_executor_artifact(path: Path) -> dict[str, object]:
    return _load_contract_artifact(path)


def _load_contract_artifact(path: Path) -> dict[str, object]:
    if not path.exists():
        msg = f"contract artifact not found: {path}"
        raise RuntimeError(msg)
    artifact = json.loads(path.read_text(encoding="utf-8"))
    return {
        "abi": artifact["abi"],
        "bytecode": artifact["bytecode"]["object"],
    }


def _deploy_executor(
    *,
    w3: Web3,
    caller: str,
    artifact: dict[str, object],
    pool_address: str,
    max_trade_size: int,
) -> Contract:
    contract = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    tx_hash = contract.constructor(
        pool_address,
        caller,
        max_trade_size,
        0,
        100,
    ).transact({"from": caller, "gas": 5_000_000})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    return w3.eth.contract(address=receipt.contractAddress, abi=artifact["abi"])


def _deploy_flash_loan_pool(
    *,
    w3: Web3,
    caller: str,
    artifact: dict[str, object],
    premium: int,
) -> Contract:
    contract = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    tx_hash = contract.constructor(premium).transact({"from": caller, "gas": 2_000_000})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    return w3.eth.contract(address=receipt.contractAddress, abi=artifact["abi"])


def _allow_tokens_and_targets(
    *,
    w3: Web3,
    executor: Contract,
    caller: str,
    swap_calls: list[dict[str, object]],
) -> None:
    tokens = {Web3.to_checksum_address(str(call["approval_token"])) for call in swap_calls}
    targets = {Web3.to_checksum_address(str(call["target"])) for call in swap_calls} | {
        Web3.to_checksum_address(str(call["approval_spender"])) for call in swap_calls
    }
    allowed = True
    for token in sorted(tokens):
        tx_hash = executor.functions.setAllowedToken(token, allowed).transact({
            "from": caller,
            "gas": 100_000,
        })
        w3.eth.wait_for_transaction_receipt(tx_hash)
    for target in sorted(targets):
        tx_hash = executor.functions.setAllowedTarget(target, allowed).transact({
            "from": caller,
            "gas": 100_000,
        })
        w3.eth.wait_for_transaction_receipt(tx_hash)


def _fund_executor_from_holder(
    *,
    w3: Web3,
    token: str,
    holder: str,
    recipient: str,
    amount: int,
) -> None:
    token_contract = w3.eth.contract(address=token, abi=ERC20_ABI)
    holder_balance = token_contract.functions.balanceOf(holder).call()
    if holder_balance < amount:
        msg = f"holder {holder} has {holder_balance}, needs {amount}"
        raise RuntimeError(msg)

    w3.provider.make_request("anvil_setBalance", [holder, hex(10**18)])
    w3.provider.make_request("anvil_impersonateAccount", [holder])
    try:
        tx_hash = token_contract.functions.transfer(recipient, amount).transact({
            "from": holder,
            "gas": 100_000,
        })
        w3.eth.wait_for_transaction_receipt(tx_hash)
    finally:
        w3.provider.make_request("anvil_stopImpersonatingAccount", [holder])

    recipient_balance = token_contract.functions.balanceOf(recipient).call()
    if recipient_balance < amount:
        msg = f"funding failed from {holder}; recipient has {recipient_balance}"
        raise RuntimeError(msg)


def _fund_executor_by_storage_override(
    *,
    w3: Web3,
    token: str,
    recipient: str,
    amount: int,
    balance_slot: int,
) -> None:
    token_contract = w3.eth.contract(address=token, abi=ERC20_ABI)
    storage_key = _solidity_mapping_storage_key(
        key=Web3.to_checksum_address(recipient),
        slot=balance_slot,
    )
    response = w3.provider.make_request(
        "anvil_setStorageAt",
        [
            Web3.to_checksum_address(token),
            hex(storage_key),
            _uint256_to_hex(amount),
        ],
    )
    if response.get("error"):
        msg = f"storage funding failed: {response['error']}"
        raise RuntimeError(msg)
    recipient_balance = token_contract.functions.balanceOf(recipient).call()
    if recipient_balance < amount:
        msg = f"storage funding failed; recipient has {recipient_balance}"
        raise RuntimeError(msg)


def _funding_holder_for_asset(asset: str, *, fallback: str) -> str:
    return DEFAULT_FUNDING_HOLDERS.get(
        Web3.to_checksum_address(asset),
        Web3.to_checksum_address(fallback),
    )


def _solidity_mapping_storage_key(*, key: str, slot: int) -> int:
    return int.from_bytes(
        keccak(int(key, 16).to_bytes(32, "big") + slot.to_bytes(32, "big")),
        "big",
    )


def _uint256_to_hex(value: int) -> str:
    return "0x" + value.to_bytes(32, "big").hex()


def _swap_call_tuple(call: dict[str, object]) -> tuple[str, bytes, int, str, str, int]:
    return (
        Web3.to_checksum_address(str(call["target"])),
        HexBytes(str(call["data"])),
        int(call["value"]),
        Web3.to_checksum_address(str(call["approval_token"])),
        Web3.to_checksum_address(str(call["approval_spender"])),
        int(call["approval_amount"]),
    )


def _classify_revert(exc: Exception) -> str:
    text = str(exc)
    if _error_selector("ProfitBelowMinimum(uint256,uint256)") in text:
        return "ProfitBelowMinimum"
    if _error_selector("SwapFailed(address,bytes)") in text:
        return "SwapFailed"
    if _error_selector("TargetNotAllowed(address)") in text:
        return "TargetNotAllowed"
    if _error_selector("TokenNotAllowed(address)") in text:
        return "TokenNotAllowed"
    return type(exc).__name__


def _error_selector(signature: str) -> str:
    return "0x" + keccak(text=signature).hex()[:8]


if __name__ == "__main__":
    main()
