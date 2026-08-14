from decimal import Decimal

import pytest

from degenbot.curve.quote_watcher import (
    DEFAULT_POOL_ADDRESS,
    DEFAULT_TOKEN_IN_ADDRESS,
    DEFAULT_TOKEN_OUT_ADDRESS,
    QuoteSource,
    calculate_quote_rate,
    evaluate_threshold,
    parse_token_quantity,
    parse_watcher_args,
)


def test_parse_watcher_args_uses_eth_rpc_url_and_curve_defaults():
    config = parse_watcher_args(
        [],
        env={"ETH_RPC_URL": "https://eth-mainnet.g.alchemy.com/v2/test-key"},
    )

    assert config.chain_id == 1
    assert config.rpc_url == "https://eth-mainnet.g.alchemy.com/v2/test-key"
    assert config.pool_address == DEFAULT_POOL_ADDRESS
    assert config.token_in_address == DEFAULT_TOKEN_IN_ADDRESS
    assert config.token_out_address == DEFAULT_TOKEN_OUT_ADDRESS
    assert config.amount_in == Decimal(1)
    assert config.interval_seconds == Decimal(15)
    assert config.threshold == Decimal("1.01")
    assert config.quote_source is QuoteSource.DEGENBOT
    assert config.coin_index_in == 0
    assert config.coin_index_out == 1
    assert config.iterations is None


def test_parse_watcher_args_accepts_cli_overrides():
    config = parse_watcher_args(
        [
            "--chain-id",
            "1",
            "--rpc-url",
            "http://127.0.0.1:8545",
            "--pool",
            "0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7",
            "--token-in",
            "0x6b175474e89094c44da98b954eedeac495271d0f",
            "--token-out",
            "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "--amount-in",
            "2.5",
            "--interval",
            "0.25",
            "--threshold",
            "1.0002",
            "--quote-source",
            "web3",
            "--coin-index-in",
            "2",
            "--coin-index-out",
            "1",
            "--iterations",
            "3",
        ],
        env={},
    )

    assert config.rpc_url == "http://127.0.0.1:8545"
    assert config.token_in_address == DEFAULT_TOKEN_IN_ADDRESS
    assert config.token_out_address == DEFAULT_TOKEN_OUT_ADDRESS
    assert config.amount_in == Decimal("2.5")
    assert config.interval_seconds == Decimal("0.25")
    assert config.threshold == Decimal("1.0002")
    assert config.quote_source is QuoteSource.WEB3
    assert config.coin_index_in == 2
    assert config.coin_index_out == 1
    assert config.iterations == 3


def test_parse_watcher_args_requires_rpc_url_from_cli_or_env():
    with pytest.raises(SystemExit):
        parse_watcher_args([], env={})


@pytest.mark.parametrize(
    ("human_amount", "decimals", "expected_raw"),
    [
        ("1", 18, 10**18),
        ("1.25", 18, 1_250_000_000_000_000_000),
        ("0.000001", 6, 1),
    ],
)
def test_parse_token_quantity_converts_decimal_amounts_to_raw_units(
    human_amount: str,
    decimals: int,
    expected_raw: int,
):
    assert parse_token_quantity(human_amount, decimals) == expected_raw


def test_parse_token_quantity_rejects_sub_unit_amounts():
    with pytest.raises(ValueError, match="smaller than one raw unit"):
        parse_token_quantity("0.0000001", 6)


def test_calculate_quote_rate_normalizes_token_decimals():
    assert calculate_quote_rate(
        amount_in_raw=10**18,
        amount_in_decimals=18,
        amount_out_raw=1_000_100,
        amount_out_decimals=6,
    ) == Decimal("1.0001")


def test_evaluate_threshold_reports_crossed_and_delta():
    status = evaluate_threshold(quote_rate=Decimal("1.011"), threshold=Decimal("1.01"))

    assert status.threshold_crossed is True
    assert status.threshold_delta == Decimal("0.001")


def test_evaluate_threshold_reports_below_threshold():
    status = evaluate_threshold(quote_rate=Decimal("0.9998"), threshold=Decimal("1.0000"))

    assert status.threshold_crossed is False
    assert status.threshold_delta == Decimal("-0.0002")
