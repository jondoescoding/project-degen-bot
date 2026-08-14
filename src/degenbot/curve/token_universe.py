from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from web3 import Web3

CURVE_MAIN_POOLS_API_URL = "https://api.curve.fi/v1/getPools/ethereum/main"
NATIVE_ETH_PLACEHOLDER = Web3.to_checksum_address("0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE")
STABLE_SYMBOL_PATTERN = re.compile(
    r"^(a?l?USD|USDC|USDT|USDe|crvUSD|FRAX|sUSD|LUSD|PYUSD|GUSD|TUSD|USDP|"
    r"alUSD|MIM|BUSD|USDD|DOLA|USDK|USDN|USDL|USDS|USDX|DAI)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class CurveTokenUniverse:
    tokens: dict[str, str]
    skipped_native_symbols: tuple[str, ...]


def load_curve_token_universe(
    *,
    profile: str,
    url: str = CURVE_MAIN_POOLS_API_URL,
) -> CurveTokenUniverse:
    parsed_url = urlparse(url)
    if parsed_url.scheme not in {"https", "http"}:
        msg = "Curve API URL must use http or https"
        raise ValueError(msg)
    request = urllib.request.Request(  # noqa: S310 - URL scheme is validated above.
        url,
        headers={"User-Agent": "Mozilla/5.0 curve-monitor-research"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
        payload = json.load(response)
    pools = payload.get("data", {}).get("poolData", [])
    if not isinstance(pools, list):
        msg = "Curve API response missing data.poolData"
        raise TypeError(msg)
    return token_universe_from_pool_data(pools, profile=profile)


def token_universe_from_pool_data(
    pools: list[dict[str, Any]],
    *,
    profile: str,
) -> CurveTokenUniverse:
    if profile not in {"stable", "all"}:
        msg = "profile must be stable or all"
        raise ValueError(msg)

    tokens: dict[str, str] = {}
    skipped_native_symbols: list[str] = []
    for pool in pools:
        for key in ("coins", "underlyingCoins"):
            coins = pool.get(key, [])
            if not isinstance(coins, list):
                continue
            for coin in coins:
                if not isinstance(coin, dict):
                    continue
                symbol = str(coin.get("symbol") or "").strip()
                address = str(coin.get("address") or "").strip()
                if not symbol or not address:
                    continue
                checksum_address = Web3.to_checksum_address(address)
                if checksum_address == NATIVE_ETH_PLACEHOLDER:
                    skipped_native_symbols.append(symbol)
                    continue
                if profile == "stable" and not STABLE_SYMBOL_PATTERN.match(symbol):
                    continue
                _add_unique_symbol(tokens, symbol=symbol, address=checksum_address)
    return CurveTokenUniverse(
        tokens=dict(sorted(tokens.items(), key=lambda item: item[0].upper())),
        skipped_native_symbols=tuple(sorted(set(skipped_native_symbols))),
    )


def _add_unique_symbol(tokens: dict[str, str], *, symbol: str, address: str) -> None:
    normalized_symbol = _normalize_symbol(symbol)
    existing = tokens.get(normalized_symbol)
    if existing is None:
        tokens[normalized_symbol] = address
        return
    if Web3.to_checksum_address(existing) == Web3.to_checksum_address(address):
        return
    suffix = 2
    while f"{normalized_symbol}_{suffix}" in tokens:
        suffix += 1
    tokens[f"{normalized_symbol}_{suffix}"] = address


def _normalize_symbol(symbol: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_]+", "_", symbol.strip())
    return normalized.strip("_") or "TOKEN"
