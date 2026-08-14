import pytest

from degenbot.curve.stableswap_ng import (
    STABLESWAP_NG_POOL_ABI,
    OnChainStableswapNgQuoter,
    StableswapNgQuote,
)


class FakeContractCall:
    def __init__(self, result: int, calls: list[tuple[str, tuple[int, ...], int | str | None]]):
        self._result = result
        self._calls = calls
        self._name = ""
        self._args: tuple[int, ...] = ()

    def bind(self, name: str, args: tuple[int, ...]) -> "FakeContractCall":
        self._name = name
        self._args = args
        return self

    def call(self, *, block_identifier: int | str | None = None) -> int:
        self._calls.append((self._name, self._args, block_identifier))
        return self._result


class FakeContractFunctions:
    def __init__(self, result: int):
        self.calls: list[tuple[str, tuple[int, ...], int | str | None]] = []
        self._result = result

    def get_dy(self, i: int, j: int, dx: int) -> FakeContractCall:
        return FakeContractCall(self._result, self.calls).bind("get_dy", (i, j, dx))

    def get_dx(self, i: int, j: int, dy: int) -> FakeContractCall:
        return FakeContractCall(self._result, self.calls).bind("get_dx", (i, j, dy))

    def get_dy_underlying(self, i: int, j: int, dx: int) -> FakeContractCall:
        return FakeContractCall(self._result, self.calls).bind(
            "get_dy_underlying",
            (i, j, dx),
        )

    def get_dx_underlying(self, i: int, j: int, dy: int) -> FakeContractCall:
        return FakeContractCall(self._result, self.calls).bind(
            "get_dx_underlying",
            (i, j, dy),
        )

    def dynamic_fee(self, i: int, j: int) -> FakeContractCall:
        return FakeContractCall(self._result, self.calls).bind("dynamic_fee", (i, j))


class FakeContract:
    def __init__(self, result: int = 1234):
        self.functions = FakeContractFunctions(result)


def test_stableswap_ng_abi_exposes_quote_functions():
    function_names = {entry["name"] for entry in STABLESWAP_NG_POOL_ABI}

    assert {
        "get_dy",
        "get_dx",
        "get_dy_underlying",
        "get_dx_underlying",
        "dynamic_fee",
    } <= function_names


def test_quote_exact_input_calls_get_dy():
    contract = FakeContract(result=999_768)
    quoter = OnChainStableswapNgQuoter(pool_contract=contract, pool_address="0xpool")

    quote = quoter.quote_exact_input(coin_index_in=0, coin_index_out=1, amount_in=10**18)

    assert quote == StableswapNgQuote(
        pool_address="0xpool",
        function_name="get_dy",
        coin_index_in=0,
        coin_index_out=1,
        amount_in=10**18,
        amount_out=999_768,
        block_identifier=None,
    )
    assert contract.functions.calls == [("get_dy", (0, 1, 10**18), None)]


def test_quote_exact_output_calls_get_dx_at_block():
    contract = FakeContract(result=1_001_000)
    quoter = OnChainStableswapNgQuoter(pool_contract=contract, pool_address="0xpool")

    quote = quoter.quote_exact_output(
        coin_index_in=1,
        coin_index_out=0,
        amount_out=10**18,
        block_identifier=20,
    )

    assert quote.amount_in == 1_001_000
    assert quote.amount_out == 10**18
    assert quote.function_name == "get_dx"
    assert quote.block_identifier == 20
    assert contract.functions.calls == [("get_dx", (1, 0, 10**18), 20)]


def test_underlying_quotes_call_underlying_functions():
    contract = FakeContract(result=42)
    quoter = OnChainStableswapNgQuoter(pool_contract=contract, pool_address="0xpool")

    exact_input = quoter.quote_exact_input(
        coin_index_in=0,
        coin_index_out=2,
        amount_in=100,
        underlying=True,
    )
    exact_output = quoter.quote_exact_output(
        coin_index_in=2,
        coin_index_out=0,
        amount_out=50,
        underlying=True,
    )

    assert exact_input.function_name == "get_dy_underlying"
    assert exact_output.function_name == "get_dx_underlying"
    assert contract.functions.calls == [
        ("get_dy_underlying", (0, 2, 100), None),
        ("get_dx_underlying", (2, 0, 50), None),
    ]


def test_dynamic_fee_call_is_available_for_pair():
    contract = FakeContract(result=4_000_000)
    quoter = OnChainStableswapNgQuoter(pool_contract=contract, pool_address="0xpool")

    assert (
        quoter.dynamic_fee(coin_index_in=0, coin_index_out=1, block_identifier="latest")
        == 4_000_000
    )
    assert contract.functions.calls == [("dynamic_fee", (0, 1), "latest")]


@pytest.mark.parametrize(
    ("coin_index_in", "coin_index_out", "amount_in"),
    [(-1, 1, 100), (0, -1, 100), (0, 1, 0)],
)
def test_quote_exact_input_rejects_invalid_quote_inputs(
    coin_index_in: int,
    coin_index_out: int,
    amount_in: int,
):
    quoter = OnChainStableswapNgQuoter(pool_contract=FakeContract(), pool_address="0xpool")

    with pytest.raises(ValueError, match=r"zero or greater|greater than zero"):
        quoter.quote_exact_input(
            coin_index_in=coin_index_in,
            coin_index_out=coin_index_out,
            amount_in=amount_in,
        )
