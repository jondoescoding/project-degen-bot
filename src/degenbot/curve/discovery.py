from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self

from web3 import Web3

from degenbot.curve.abi import CURVE_METAREGISTRY_ABI

if TYPE_CHECKING:
    from collections.abc import Iterable

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
METAREGISTRY_ADDRESS_PROVIDER_ID = 7
CURVE_ADDRESS_PROVIDER_ADDRESS_BY_CHAIN = {
    1: Web3.to_checksum_address("0x0000000022D53366457F9d5E68Ec105046FC4383"),
}
CURVE_ADDRESS_PROVIDER_ABI: list[dict[str, object]] = [
    {
        "name": "get_address",
        "type": "function",
        "stateMutability": "view",
        "inputs": [{"name": "_id", "type": "uint256"}],
        "outputs": [{"name": "", "type": "address"}],
    }
]


class ContractCall(Protocol):
    def call(self) -> object: ...


class AddressProviderFunctions(Protocol):
    def get_address(self, address_id: int) -> ContractCall: ...


class AddressProviderContract(Protocol):
    functions: AddressProviderFunctions


class MetaRegistryFunctions(Protocol):
    def find_pools_for_coins(self, token_in: str, token_out: str) -> ContractCall: ...

    def get_pool_name(self, pool: str) -> ContractCall: ...

    def get_n_coins(self, pool: str) -> ContractCall: ...

    def get_n_underlying_coins(self, pool: str) -> ContractCall: ...

    def get_coins(self, pool: str) -> ContractCall: ...

    def get_underlying_coins(self, pool: str) -> ContractCall: ...

    def get_decimals(self, pool: str) -> ContractCall: ...

    def get_underlying_decimals(self, pool: str) -> ContractCall: ...

    def get_balances(self, pool: str) -> ContractCall: ...

    def get_underlying_balances(self, pool: str) -> ContractCall: ...

    def get_lp_token(self, pool: str) -> ContractCall: ...

    def get_pool_asset_type(self, pool: str) -> ContractCall: ...

    def is_meta(self, pool: str) -> ContractCall: ...

    def get_coin_indices(self, pool: str, token_in: str, token_out: str) -> ContractCall: ...

    def get_registry_handlers_from_pool(self, pool: str) -> ContractCall: ...


class MetaRegistryContract(Protocol):
    functions: MetaRegistryFunctions


@dataclass(frozen=True, slots=True)
class CurvePoolMetadata:
    address: str
    name: str
    coins: tuple[str, ...]
    underlying_coins: tuple[str, ...]
    decimals: tuple[int, ...]
    underlying_decimals: tuple[int, ...]
    balances: tuple[int, ...]
    underlying_balances: tuple[int, ...]
    lp_token: str
    asset_type: int
    is_meta: bool
    registry_source: str
    registry_handlers: tuple[str, ...]
    coin_index_in: int | None = None
    coin_index_out: int | None = None
    underlying: bool | None = None


class CurveMetaRegistryDiscovery:
    def __init__(
        self,
        *,
        address_provider_contract: AddressProviderContract,
        metaregistry_contract: MetaRegistryContract,
        registry_source: str,
    ) -> None:
        self.address_provider_contract = address_provider_contract
        self.metaregistry_contract = metaregistry_contract
        self.registry_source = registry_source

    @classmethod
    def from_web3(
        cls,
        *,
        w3: Web3,
        chain_id: int = 1,
        address_provider_address: str | None = None,
        metaregistry_address: str | None = None,
    ) -> Self:
        provider_address = Web3.to_checksum_address(
            address_provider_address or CURVE_ADDRESS_PROVIDER_ADDRESS_BY_CHAIN[chain_id]
        )
        address_provider_contract = w3.eth.contract(
            address=provider_address,
            abi=CURVE_ADDRESS_PROVIDER_ABI,
        )
        if metaregistry_address is None:
            metaregistry_address = address_provider_contract.functions.get_address(
                METAREGISTRY_ADDRESS_PROVIDER_ID
            ).call()
        metaregistry_contract = w3.eth.contract(
            address=Web3.to_checksum_address(metaregistry_address),
            abi=CURVE_METAREGISTRY_ABI,
        )
        return cls(
            address_provider_contract=address_provider_contract,
            metaregistry_contract=metaregistry_contract,
            registry_source="metaregistry",
        )

    def resolve_metaregistry_address(self) -> str:
        address = self.address_provider_contract.functions.get_address(
            METAREGISTRY_ADDRESS_PROVIDER_ID
        ).call()
        return Web3.to_checksum_address(address)

    def find_pools_for_pair(self, token_in: str, token_out: str) -> tuple[str, ...]:
        pools = self.metaregistry_contract.functions.find_pools_for_coins(
            Web3.to_checksum_address(token_in),
            Web3.to_checksum_address(token_out),
        ).call()
        return tuple(_filter_addresses(pools))

    def get_pool_metadata(
        self,
        pool_address: str,
        *,
        token_in: str | None = None,
        token_out: str | None = None,
    ) -> CurvePoolMetadata:
        pool = Web3.to_checksum_address(pool_address)
        n_coins = _as_count(self.metaregistry_contract.functions.get_n_coins(pool).call())
        n_underlying = _as_count(
            self.metaregistry_contract.functions.get_n_underlying_coins(pool).call()
        )

        coin_index_in = None
        coin_index_out = None
        underlying = None
        if token_in is not None and token_out is not None:
            coin_index_in, coin_index_out, underlying = (
                self.metaregistry_contract.functions.get_coin_indices(
                    pool,
                    Web3.to_checksum_address(token_in),
                    Web3.to_checksum_address(token_out),
                ).call()
            )

        return CurvePoolMetadata(
            address=pool,
            name=self.metaregistry_contract.functions.get_pool_name(pool).call(),
            coins=tuple(
                _filter_addresses(
                    self.metaregistry_contract.functions.get_coins(pool).call(),
                    limit=n_coins,
                )
            ),
            underlying_coins=tuple(
                _filter_addresses(
                    self.metaregistry_contract.functions.get_underlying_coins(pool).call(),
                    limit=n_underlying,
                )
            ),
            decimals=_take_ints(
                self.metaregistry_contract.functions.get_decimals(pool).call(),
                limit=n_coins,
            ),
            underlying_decimals=_take_ints(
                self.metaregistry_contract.functions.get_underlying_decimals(pool).call(),
                limit=n_underlying,
            ),
            balances=_take_ints(
                self.metaregistry_contract.functions.get_balances(pool).call(),
                limit=n_coins,
            ),
            underlying_balances=_take_ints(
                self.metaregistry_contract.functions.get_underlying_balances(pool).call(),
                limit=n_underlying,
            ),
            lp_token=Web3.to_checksum_address(
                self.metaregistry_contract.functions.get_lp_token(pool).call()
            ),
            asset_type=int(self.metaregistry_contract.functions.get_pool_asset_type(pool).call()),
            is_meta=bool(self.metaregistry_contract.functions.is_meta(pool).call()),
            registry_source=self.registry_source,
            registry_handlers=tuple(
                _filter_addresses(
                    self.metaregistry_contract.functions.get_registry_handlers_from_pool(
                        pool
                    ).call()
                )
            ),
            coin_index_in=int(coin_index_in) if coin_index_in is not None else None,
            coin_index_out=int(coin_index_out) if coin_index_out is not None else None,
            underlying=bool(underlying) if underlying is not None else None,
        )


def _as_count(value: object) -> int:
    if isinstance(value, list | tuple):
        return int(value[0])
    return int(value)


def _take_ints(values: Iterable[object], *, limit: int) -> tuple[int, ...]:
    return tuple(int(value) for value in list(values)[:limit])


def _filter_addresses(values: Iterable[object], *, limit: int | None = None) -> tuple[str, ...]:
    selected_values = list(values) if limit is None else list(values)[:limit]
    return tuple(
        Web3.to_checksum_address(value)
        for value in selected_values
        if Web3.to_checksum_address(value) != ZERO_ADDRESS
    )
