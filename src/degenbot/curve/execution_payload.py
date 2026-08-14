from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from web3 import Web3

if TYPE_CHECKING:
    from collections.abc import Iterable

    from degenbot.curve.route_scanner import RouteQuote


BASIS_POINT_SCALE = 10_000
AAVE_POOL = Web3.to_checksum_address("0xDeBF20617708857ebe4F679508E7b7863a8A8EeE")
UNSUPPORTED_EXECUTOR_POOL_REASONS = {
    AAVE_POOL: (
        "Aave Curve pool standard exchange_underlying reverted in fork probe; "
        "pool needs a dedicated executor adapter or exclusion"
    ),
}

CURVE_EXCHANGE_ABI: list[dict[str, object]] = [
    {
        "name": "exchange",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dx", "type": "uint256"},
            {"name": "min_dy", "type": "uint256"},
        ],
        "outputs": [],
    },
    {
        "name": "exchange_underlying",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dx", "type": "uint256"},
            {"name": "min_dy", "type": "uint256"},
        ],
        "outputs": [],
    },
]


class UnsupportedCurveExecutorPayload(ValueError):
    def __init__(self, *, pool_address: str, pool_name: str, reason: str) -> None:
        self.pool_address = Web3.to_checksum_address(pool_address)
        self.pool_name = pool_name
        self.reason = reason
        super().__init__(
            f"unsupported Curve executor payload: {reason}: {pool_name} {self.pool_address}"
        )


@dataclass(frozen=True, slots=True)
class CurveExecutorSwapCall:
    target: str
    data: str
    value: int
    approval_token: str
    approval_spender: str
    approval_amount: int
    function_name: str
    token_in: str
    token_out: str
    amount_in: int
    quoted_amount_out: int
    min_amount_out: int

    def to_record(self) -> dict[str, object]:
        return {
            "target": self.target,
            "data": self.data,
            "value": self.value,
            "approval_token": self.approval_token,
            "approval_spender": self.approval_spender,
            "approval_amount": self.approval_amount,
            "function_name": self.function_name,
            "token_in": self.token_in,
            "token_out": self.token_out,
            "amount_in": self.amount_in,
            "quoted_amount_out": self.quoted_amount_out,
            "min_amount_out": self.min_amount_out,
        }


def build_curve_executor_swap_calls(
    quotes: Iterable[RouteQuote],
    *,
    slippage_bps: int,
) -> tuple[CurveExecutorSwapCall, ...]:
    if slippage_bps < 0 or slippage_bps > BASIS_POINT_SCALE:
        msg = "slippage_bps must be between 0 and 10000"
        raise ValueError(msg)

    quote_tuple = tuple(quotes)
    for quote in quote_tuple:
        _validate_executable_pool(quote)
    return tuple(_build_swap_call(quote=quote, slippage_bps=slippage_bps) for quote in quote_tuple)


def _validate_executable_pool(quote: RouteQuote) -> None:
    pool_address = Web3.to_checksum_address(quote.hop.pool_address)
    reason = UNSUPPORTED_EXECUTOR_POOL_REASONS.get(pool_address)
    if reason is not None:
        raise UnsupportedCurveExecutorPayload(
            pool_address=pool_address,
            pool_name=quote.hop.pool_name,
            reason=reason,
        )


def _build_swap_call(*, quote: RouteQuote, slippage_bps: int) -> CurveExecutorSwapCall:
    if quote.amount_in <= 0:
        msg = "quote amount_in must be greater than zero"
        raise ValueError(msg)
    if quote.amount_out <= 0:
        msg = "quote amount_out must be greater than zero"
        raise ValueError(msg)

    min_amount_out = quote.amount_out * (BASIS_POINT_SCALE - slippage_bps) // BASIS_POINT_SCALE
    if min_amount_out <= 0:
        msg = "min_amount_out must be greater than zero"
        raise ValueError(msg)

    target = Web3.to_checksum_address(quote.hop.pool_address)
    token_in = Web3.to_checksum_address(quote.hop.token_in)
    token_out = Web3.to_checksum_address(quote.hop.token_out)
    function_name = "exchange_underlying" if quote.hop.underlying else "exchange"
    exchange_contract = Web3().eth.contract(abi=CURVE_EXCHANGE_ABI)
    data = exchange_contract.encode_abi(
        function_name,
        args=[
            quote.hop.coin_index_in,
            quote.hop.coin_index_out,
            quote.amount_in,
            min_amount_out,
        ],
    )

    return CurveExecutorSwapCall(
        target=target,
        data=data,
        value=0,
        approval_token=token_in,
        approval_spender=target,
        approval_amount=quote.amount_in,
        function_name=function_name,
        token_in=token_in,
        token_out=token_out,
        amount_in=quote.amount_in,
        quoted_amount_out=quote.amount_out,
        min_amount_out=min_amount_out,
    )
