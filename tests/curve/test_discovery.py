from degenbot.curve.discovery import (
    CURVE_ADDRESS_PROVIDER_ADDRESS_BY_CHAIN,
    METAREGISTRY_ADDRESS_PROVIDER_ID,
    CurveMetaRegistryDiscovery,
    CurvePoolMetadata,
)

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
ADDRESS_PROVIDER = "0x0000000022D53366457F9d5E68Ec105046FC4383"
METAREGISTRY = "0xF98B45FA17DE75FB1aD0e7aFD971b0ca00e379fC"
TOKEN_A = "0x1111111111111111111111111111111111111111"
TOKEN_B = "0x2222222222222222222222222222222222222222"
TOKEN_C = "0x3333333333333333333333333333333333333333"
POOL = "0x4444444444444444444444444444444444444444"
LP_TOKEN = "0x5555555555555555555555555555555555555555"


class FakeCall:
    def __init__(self, result):
        self._result = result

    def call(self):
        return self._result


class FakeAddressProviderFunctions:
    def __init__(self):
        self.calls: list[tuple[str, int]] = []

    def get_address(self, address_id: int) -> FakeCall:
        self.calls.append(("get_address", address_id))
        return FakeCall(METAREGISTRY)


class FakeAddressProvider:
    def __init__(self):
        self.functions = FakeAddressProviderFunctions()


class FakeMetaRegistryFunctions:
    def __init__(self):
        self.calls: list[tuple] = []

    def find_pools_for_coins(self, token_in: str, token_out: str) -> FakeCall:
        self.calls.append(("find_pools_for_coins", token_in, token_out))
        return FakeCall([POOL, ZERO_ADDRESS])

    def get_pool_name(self, pool: str) -> FakeCall:
        self.calls.append(("get_pool_name", pool))
        return FakeCall("Test NG Pool")

    def get_n_coins(self, pool: str) -> FakeCall:
        self.calls.append(("get_n_coins", pool))
        return FakeCall(2)

    def get_n_underlying_coins(self, pool: str) -> FakeCall:
        self.calls.append(("get_n_underlying_coins", pool))
        return FakeCall(3)

    def get_coins(self, pool: str) -> FakeCall:
        self.calls.append(("get_coins", pool))
        return FakeCall([TOKEN_A, TOKEN_B, ZERO_ADDRESS, ZERO_ADDRESS])

    def get_underlying_coins(self, pool: str) -> FakeCall:
        self.calls.append(("get_underlying_coins", pool))
        return FakeCall([TOKEN_A, TOKEN_B, TOKEN_C, ZERO_ADDRESS])

    def get_decimals(self, pool: str) -> FakeCall:
        self.calls.append(("get_decimals", pool))
        return FakeCall([18, 6, 0, 0])

    def get_underlying_decimals(self, pool: str) -> FakeCall:
        self.calls.append(("get_underlying_decimals", pool))
        return FakeCall([18, 6, 6, 0])

    def get_balances(self, pool: str) -> FakeCall:
        self.calls.append(("get_balances", pool))
        return FakeCall([10**18, 2_000_000, 0, 0])

    def get_underlying_balances(self, pool: str) -> FakeCall:
        self.calls.append(("get_underlying_balances", pool))
        return FakeCall([10**18, 2_000_000, 3_000_000, 0])

    def get_lp_token(self, pool: str) -> FakeCall:
        self.calls.append(("get_lp_token", pool))
        return FakeCall(LP_TOKEN)

    def get_pool_asset_type(self, pool: str) -> FakeCall:
        self.calls.append(("get_pool_asset_type", pool))
        return FakeCall(0)

    def is_meta(self, pool: str) -> FakeCall:
        self.calls.append(("is_meta", pool))
        return FakeCall(result=True)

    def get_coin_indices(self, pool: str, token_in: str, token_out: str) -> FakeCall:
        self.calls.append(("get_coin_indices", pool, token_in, token_out))
        return FakeCall((0, 1, False))

    def get_registry_handlers_from_pool(self, pool: str) -> FakeCall:
        self.calls.append(("get_registry_handlers_from_pool", pool))
        return FakeCall(["0x6666666666666666666666666666666666666666", ZERO_ADDRESS])


class FakeMetaRegistry:
    def __init__(self):
        self.functions = FakeMetaRegistryFunctions()


def test_mainnet_address_provider_constant_is_available():
    assert CURVE_ADDRESS_PROVIDER_ADDRESS_BY_CHAIN[1] == ADDRESS_PROVIDER
    assert METAREGISTRY_ADDRESS_PROVIDER_ID == 7


def test_resolve_metaregistry_address_reads_address_provider_id_7():
    address_provider = FakeAddressProvider()
    discovery = CurveMetaRegistryDiscovery(
        address_provider_contract=address_provider,
        metaregistry_contract=FakeMetaRegistry(),
        registry_source="metaregistry",
    )

    assert discovery.resolve_metaregistry_address() == METAREGISTRY
    assert address_provider.functions.calls == [("get_address", 7)]


def test_find_pools_for_pair_filters_empty_addresses():
    metaregistry = FakeMetaRegistry()
    discovery = CurveMetaRegistryDiscovery(
        address_provider_contract=FakeAddressProvider(),
        metaregistry_contract=metaregistry,
        registry_source="metaregistry",
    )

    pools = discovery.find_pools_for_pair(TOKEN_A, TOKEN_B)

    assert pools == (POOL,)
    assert metaregistry.functions.calls[0] == ("find_pools_for_coins", TOKEN_A, TOKEN_B)


def test_get_pool_metadata_normalizes_metaregistry_arrays():
    discovery = CurveMetaRegistryDiscovery(
        address_provider_contract=FakeAddressProvider(),
        metaregistry_contract=FakeMetaRegistry(),
        registry_source="metaregistry",
    )

    metadata = discovery.get_pool_metadata(POOL, token_in=TOKEN_A, token_out=TOKEN_B)

    assert metadata == CurvePoolMetadata(
        address=POOL,
        name="Test NG Pool",
        coins=(TOKEN_A, TOKEN_B),
        underlying_coins=(TOKEN_A, TOKEN_B, TOKEN_C),
        decimals=(18, 6),
        underlying_decimals=(18, 6, 6),
        balances=(10**18, 2_000_000),
        underlying_balances=(10**18, 2_000_000, 3_000_000),
        lp_token=LP_TOKEN,
        asset_type=0,
        is_meta=True,
        registry_source="metaregistry",
        registry_handlers=("0x6666666666666666666666666666666666666666",),
        coin_index_in=0,
        coin_index_out=1,
        underlying=False,
    )
