from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self

from web3 import Web3

if TYPE_CHECKING:
    from web3.types import BlockIdentifier


STABLESWAP_NG_POOL_ABI: list[dict[str, object]] = [
    {
        "name": "get_dy",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dx", "type": "uint256"},
        ],
        "outputs": [{"name": "dy", "type": "uint256"}],
    },
    {
        "name": "get_dx",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dy", "type": "uint256"},
        ],
        "outputs": [{"name": "dx", "type": "uint256"}],
    },
    {
        "name": "get_dy_underlying",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dx", "type": "uint256"},
        ],
        "outputs": [{"name": "dy", "type": "uint256"}],
    },
    {
        "name": "get_dx_underlying",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
            {"name": "dy", "type": "uint256"},
        ],
        "outputs": [{"name": "dx", "type": "uint256"}],
    },
    {
        "name": "dynamic_fee",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "i", "type": "int128"},
            {"name": "j", "type": "int128"},
        ],
        "outputs": [{"name": "fee", "type": "uint256"}],
    },
    {
        "name": "stored_rates",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "rates", "type": "uint256[]"}],
    },
]


class ContractCall(Protocol):
    def call(self, *, block_identifier: BlockIdentifier | None = None) -> int: ...


class StableswapNgContractFunctions(Protocol):
    def get_dy(self, i: int, j: int, dx: int) -> ContractCall: ...

    def get_dx(self, i: int, j: int, dy: int) -> ContractCall: ...

    def get_dy_underlying(self, i: int, j: int, dx: int) -> ContractCall: ...

    def get_dx_underlying(self, i: int, j: int, dy: int) -> ContractCall: ...

    def dynamic_fee(self, i: int, j: int) -> ContractCall: ...


class StableswapNgPoolContract(Protocol):
    functions: StableswapNgContractFunctions


@dataclass(frozen=True, slots=True)
class StableswapNgQuote:
    pool_address: str
    function_name: str
    coin_index_in: int
    coin_index_out: int
    amount_in: int
    amount_out: int
    block_identifier: BlockIdentifier | None


class OnChainStableswapNgQuoter:
    """Thin dry-run wrapper around official Stableswap-NG quote functions.

    This intentionally delegates quote math to the deployed pool contract. That keeps dynamic fees,
    rate-provider assets, rebasing assets, and ERC-4626 rates aligned with live contract behavior
    until this repo has local NG invariant math with fork-test coverage.
    """

    def __init__(self, *, pool_contract: StableswapNgPoolContract, pool_address: str) -> None:
        self.pool_contract = pool_contract
        self.pool_address = pool_address

    @classmethod
    def from_web3(cls, *, w3: Web3, pool_address: str) -> Self:
        checksum_pool_address = Web3.to_checksum_address(pool_address)
        return cls(
            pool_contract=w3.eth.contract(
                address=checksum_pool_address,
                abi=STABLESWAP_NG_POOL_ABI,
            ),
            pool_address=checksum_pool_address,
        )

    def quote_exact_input(
        self,
        *,
        coin_index_in: int,
        coin_index_out: int,
        amount_in: int,
        block_identifier: BlockIdentifier | None = None,
        underlying: bool = False,
    ) -> StableswapNgQuote:
        _validate_quote_inputs(
            coin_index_in=coin_index_in,
            coin_index_out=coin_index_out,
            amount=amount_in,
        )
        function_name = "get_dy_underlying" if underlying else "get_dy"
        quote_function = getattr(self.pool_contract.functions, function_name)
        amount_out = quote_function(
            coin_index_in,
            coin_index_out,
            amount_in,
        ).call(block_identifier=block_identifier)

        return StableswapNgQuote(
            pool_address=self.pool_address,
            function_name=function_name,
            coin_index_in=coin_index_in,
            coin_index_out=coin_index_out,
            amount_in=amount_in,
            amount_out=amount_out,
            block_identifier=block_identifier,
        )

    def quote_exact_output(
        self,
        *,
        coin_index_in: int,
        coin_index_out: int,
        amount_out: int,
        block_identifier: BlockIdentifier | None = None,
        underlying: bool = False,
    ) -> StableswapNgQuote:
        _validate_quote_inputs(
            coin_index_in=coin_index_in,
            coin_index_out=coin_index_out,
            amount=amount_out,
        )
        function_name = "get_dx_underlying" if underlying else "get_dx"
        quote_function = getattr(self.pool_contract.functions, function_name)
        amount_in = quote_function(
            coin_index_in,
            coin_index_out,
            amount_out,
        ).call(block_identifier=block_identifier)

        return StableswapNgQuote(
            pool_address=self.pool_address,
            function_name=function_name,
            coin_index_in=coin_index_in,
            coin_index_out=coin_index_out,
            amount_in=amount_in,
            amount_out=amount_out,
            block_identifier=block_identifier,
        )

    def dynamic_fee(
        self,
        *,
        coin_index_in: int,
        coin_index_out: int,
        block_identifier: BlockIdentifier | None = None,
    ) -> int:
        _validate_coin_indexes(coin_index_in=coin_index_in, coin_index_out=coin_index_out)
        return self.pool_contract.functions.dynamic_fee(
            coin_index_in,
            coin_index_out,
        ).call(block_identifier=block_identifier)


def _validate_quote_inputs(*, coin_index_in: int, coin_index_out: int, amount: int) -> None:
    _validate_coin_indexes(coin_index_in=coin_index_in, coin_index_out=coin_index_out)
    if amount <= 0:
        msg = "quote amount must be greater than zero"
        raise ValueError(msg)


def _validate_coin_indexes(*, coin_index_in: int, coin_index_out: int) -> None:
    if coin_index_in < 0 or coin_index_out < 0:
        msg = "coin indexes must be zero or greater"
        raise ValueError(msg)
    if coin_index_in == coin_index_out:
        msg = "coin indexes must differ"
        raise ValueError(msg)
