import pytest

from degenbot.curve.execution_payload import (
    UnsupportedCurveExecutorPayload,
    build_curve_executor_swap_calls,
)
from degenbot.curve.route_scanner import RouteHop, RouteQuote

DAI = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
AAVE_POOL = "0xDeBF20617708857ebe4F679508E7b7863a8A8EeE"
POOL_A = "0x1111111111111111111111111111111111111111"
POOL_B = "0x2222222222222222222222222222222222222222"


def test_builds_plain_curve_exchange_call_with_min_amount_out():
    quote = RouteQuote(
        hop=RouteHop(POOL_A, "plain", DAI, USDC, 0, 1, underlying=False),
        amount_in=100,
        amount_out=100,
    )

    call = build_curve_executor_swap_calls((quote,), slippage_bps=100)[0]

    assert call.target == POOL_A
    assert call.function_name == "exchange"
    assert call.value == 0
    assert call.approval_token == DAI
    assert call.approval_spender == POOL_A
    assert call.approval_amount == 100
    assert call.amount_in == 100
    assert call.quoted_amount_out == 100
    assert call.min_amount_out == 99
    assert call.data == (
        "0x3df02124"
        "0000000000000000000000000000000000000000000000000000000000000000"
        "0000000000000000000000000000000000000000000000000000000000000001"
        "0000000000000000000000000000000000000000000000000000000000000064"
        "0000000000000000000000000000000000000000000000000000000000000063"
    )


def test_builds_underlying_curve_exchange_call():
    plain_quote = RouteQuote(
        hop=RouteHop(POOL_A, "plain", DAI, USDC, 0, 1, underlying=False),
        amount_in=100,
        amount_out=105,
    )
    underlying_quote = RouteQuote(
        hop=RouteHop(POOL_B, "meta", USDC, DAI, 1, 0, underlying=True),
        amount_in=105,
        amount_out=110,
    )

    call = build_curve_executor_swap_calls(
        (plain_quote, underlying_quote),
        slippage_bps=25,
    )[1]

    assert call.function_name == "exchange_underlying"
    assert call.approval_token == USDC
    assert call.approval_spender == POOL_B
    assert call.approval_amount == 105
    assert call.data.startswith("0xa6417ed6")
    assert call.min_amount_out == 109
    assert call.to_record()["token_out"] == DAI


@pytest.mark.parametrize("slippage_bps", [-1, 10_001])
def test_rejects_invalid_slippage(slippage_bps):
    quote = RouteQuote(
        hop=RouteHop(POOL_A, "plain", DAI, USDC, 0, 1, underlying=False),
        amount_in=100,
        amount_out=100,
    )

    with pytest.raises(ValueError, match="slippage_bps"):
        build_curve_executor_swap_calls((quote,), slippage_bps=slippage_bps)


def test_rejects_zero_minimum_output_after_slippage():
    quote = RouteQuote(
        hop=RouteHop(POOL_A, "plain", DAI, USDC, 0, 1, underlying=False),
        amount_in=100,
        amount_out=1,
    )

    with pytest.raises(ValueError, match="min_amount_out"):
        build_curve_executor_swap_calls((quote,), slippage_bps=10_000)


def test_rejects_unsupported_executor_pool_before_building_calls():
    quote = RouteQuote(
        hop=RouteHop(AAVE_POOL, "aave", USDC, DAI, 1, 0, underlying=True),
        amount_in=105,
        amount_out=110,
    )

    with pytest.raises(UnsupportedCurveExecutorPayload, match="fork probe"):
        build_curve_executor_swap_calls((quote,), slippage_bps=25)


def test_builds_underlying_curve_exchange_call_as_first_hop():
    quote = RouteQuote(
        hop=RouteHop(POOL_B, "busd", USDC, DAI, 1, 0, underlying=True),
        amount_in=105,
        amount_out=110,
    )

    call = build_curve_executor_swap_calls((quote,), slippage_bps=25)[0]

    assert call.function_name == "exchange_underlying"
    assert call.approval_token == USDC
    assert call.approval_spender == POOL_B
    assert call.approval_amount == 105
    assert call.data.startswith("0xa6417ed6")
    assert call.min_amount_out == 109
