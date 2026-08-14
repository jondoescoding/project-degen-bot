import pytest

from degenbot.curve.token_universe import token_universe_from_pool_data


def test_token_universe_stable_profile_filters_to_stables_and_skips_native_eth():
    pools = [
        {
            "coins": [
                {"symbol": "DAI", "address": "0x6B175474E89094C44Da98b954EedeAC495271d0F"},
                {"symbol": "WETH", "address": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"},
                {"symbol": "ETH", "address": "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE"},
            ],
            "underlyingCoins": [
                {"symbol": "FRAX", "address": "0x853d955aCEf822Db058eb8505911ED77F175b99e"},
            ],
        }
    ]

    universe = token_universe_from_pool_data(pools, profile="stable")

    assert universe.tokens == {
        "DAI": "0x6B175474E89094C44Da98b954EedeAC495271d0F",
        "FRAX": "0x853d955aCEf822Db058eb8505911ED77F175b99e",
    }
    assert universe.skipped_native_symbols == ("ETH",)


def test_token_universe_all_profile_includes_erc20_non_stables():
    pools = [
        {
            "coins": [
                {"symbol": "WBTC", "address": "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599"},
                {"symbol": "stETH", "address": "0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84"},
            ],
        }
    ]

    universe = token_universe_from_pool_data(pools, profile="all")

    assert universe.tokens["WBTC"] == "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599"
    assert universe.tokens["stETH"] == "0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84"


def test_token_universe_suffixes_duplicate_symbols_with_different_addresses():
    pools = [
        {
            "coins": [
                {"symbol": "USD", "address": "0x1111111111111111111111111111111111111111"},
                {"symbol": "USD", "address": "0x2222222222222222222222222222222222222222"},
            ],
        }
    ]

    universe = token_universe_from_pool_data(pools, profile="all")

    assert universe.tokens == {
        "USD": "0x1111111111111111111111111111111111111111",
        "USD_2": "0x2222222222222222222222222222222222222222",
    }


def test_token_universe_rejects_unknown_profile():
    with pytest.raises(ValueError, match="profile"):
        token_universe_from_pool_data([], profile="everything")
