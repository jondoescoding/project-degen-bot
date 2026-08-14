from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

import networkx as nx

from degenbot.curve.stableswap_ng import OnChainStableswapNgQuoter

BASIS_POINT_SCALE = 10_000

if TYPE_CHECKING:
    from collections.abc import Iterable

    from web3 import Web3

    from degenbot.curve.discovery import CurvePoolMetadata


@dataclass(frozen=True, slots=True)
class RouteHop:
    pool_address: str
    pool_name: str
    token_in: str
    token_out: str
    coin_index_in: int
    coin_index_out: int
    underlying: bool

    def to_record(self) -> dict[str, object]:
        return {
            "pool_address": self.pool_address,
            "pool_name": self.pool_name,
            "token_in": self.token_in,
            "token_out": self.token_out,
            "coin_index_in": self.coin_index_in,
            "coin_index_out": self.coin_index_out,
            "underlying": self.underlying,
        }


@dataclass(frozen=True, slots=True)
class RouteQuote:
    hop: RouteHop
    amount_in: int
    amount_out: int

    def to_record(self) -> dict[str, object]:
        return {
            **self.hop.to_record(),
            "amount_in": self.amount_in,
            "amount_out": self.amount_out,
        }


@dataclass(frozen=True, slots=True)
class CurveRouteScannerConfig:
    amount_in: int
    threshold: Decimal
    gas_estimate_wei: int
    slippage_bps: int
    quote_block: int
    current_block: int
    max_stale_blocks: int


@dataclass(frozen=True, slots=True)
class RouteScanResult:
    route: tuple[RouteHop, ...]
    quotes: tuple[RouteQuote, ...]
    amount_in: int
    amount_out: int
    gross_profit: int
    profit_ratio: Decimal
    threshold: Decimal
    threshold_crossed: bool
    slippage_adjusted_amount_out: int
    slippage_adjusted_gross_profit: int
    slippage_adjusted_profit_ratio: Decimal
    slippage_adjusted_threshold_crossed: bool
    gas_estimate_wei: int
    slippage_bps: int
    quote_block: int
    current_block: int
    stale_state: bool

    def to_record(self) -> dict[str, object]:
        return {
            "event": "curve_route_candidate",
            "dry_run": True,
            "hops": [quote.to_record() for quote in self.quotes],
            "amount_in": self.amount_in,
            "amount_out": self.amount_out,
            "gross_profit": self.gross_profit,
            "profit_ratio": str(self.profit_ratio),
            "threshold": str(self.threshold),
            "threshold_crossed": self.threshold_crossed,
            "threshold_status": "crossed" if self.threshold_crossed else "below",
            "slippage_adjusted_amount_out": self.slippage_adjusted_amount_out,
            "slippage_adjusted_gross_profit": self.slippage_adjusted_gross_profit,
            "slippage_adjusted_profit_ratio": str(self.slippage_adjusted_profit_ratio),
            "slippage_adjusted_threshold_crossed": self.slippage_adjusted_threshold_crossed,
            "slippage_adjusted_threshold_status": "crossed"
            if self.slippage_adjusted_threshold_crossed
            else "below",
            "gas_estimate_wei": self.gas_estimate_wei,
            "slippage_bps": self.slippage_bps,
            "quote_block": self.quote_block,
            "current_block": self.current_block,
            "stale_state": self.stale_state,
        }


class RouteQuoter(Protocol):
    def quote(
        self,
        hop: RouteHop,
        amount_in: int,
        block_identifier: int | None,
    ) -> RouteQuote: ...


class OnChainCurveRouteQuoter:
    def __init__(self, *, w3: Web3) -> None:
        self.w3 = w3
        self._quoters: dict[str, OnChainStableswapNgQuoter] = {}

    def quote(
        self,
        hop: RouteHop,
        amount_in: int,
        block_identifier: int | None,
    ) -> RouteQuote:
        quoter = self._quoters.setdefault(
            hop.pool_address,
            OnChainStableswapNgQuoter.from_web3(w3=self.w3, pool_address=hop.pool_address),
        )
        quote = quoter.quote_exact_input(
            coin_index_in=hop.coin_index_in,
            coin_index_out=hop.coin_index_out,
            amount_in=amount_in,
            block_identifier=block_identifier,
            underlying=hop.underlying,
        )
        return RouteQuote(hop=hop, amount_in=amount_in, amount_out=quote.amount_out)


def build_token_graph(pool_metadata: Iterable[CurvePoolMetadata]) -> nx.MultiDiGraph:
    graph = nx.MultiDiGraph()
    for metadata in pool_metadata:
        _add_pool_edges(graph, metadata=metadata, tokens=metadata.coins, underlying=False)
        if metadata.underlying_coins != metadata.coins:
            _add_pool_edges(
                graph,
                metadata=metadata,
                tokens=metadata.underlying_coins,
                underlying=True,
            )
    return graph


def find_two_hop_cycles(
    graph: nx.MultiDiGraph,
    *,
    start_token: str,
    via_token: str,
) -> tuple[tuple[RouteHop, RouteHop], ...]:
    if not graph.has_edge(start_token, via_token) or not graph.has_edge(via_token, start_token):
        return ()

    routes: list[tuple[RouteHop, RouteHop]] = []
    outbound_edges = graph.get_edge_data(start_token, via_token).values()
    return_edges = graph.get_edge_data(via_token, start_token).values()
    for outbound_edge in outbound_edges:
        outbound_hop = outbound_edge["hop"]
        for return_edge in return_edges:
            return_hop = return_edge["hop"]
            if outbound_hop.pool_address == return_hop.pool_address:
                continue
            routes.append((outbound_hop, return_hop))
    return tuple(routes)


def evaluate_route(
    route: tuple[RouteHop, ...],
    *,
    quoter: RouteQuoter,
    config: CurveRouteScannerConfig,
) -> RouteScanResult:
    amount = config.amount_in
    quotes: list[RouteQuote] = []
    for hop in route:
        quote = quoter.quote(hop, amount, config.quote_block)
        quotes.append(quote)
        amount = quote.amount_out

    gross_profit = amount - config.amount_in
    profit_ratio = Decimal(amount) / Decimal(config.amount_in)
    threshold_crossed = profit_ratio >= config.threshold
    slippage_multiplier_bps = max(0, BASIS_POINT_SCALE - config.slippage_bps)
    slippage_adjusted_amount_out = amount * slippage_multiplier_bps // BASIS_POINT_SCALE
    slippage_adjusted_gross_profit = slippage_adjusted_amount_out - config.amount_in
    slippage_adjusted_profit_ratio = Decimal(slippage_adjusted_amount_out) / Decimal(
        config.amount_in
    )
    slippage_adjusted_threshold_crossed = slippage_adjusted_profit_ratio >= config.threshold
    stale_state = config.current_block - config.quote_block > config.max_stale_blocks

    return RouteScanResult(
        route=route,
        quotes=tuple(quotes),
        amount_in=config.amount_in,
        amount_out=amount,
        gross_profit=gross_profit,
        profit_ratio=profit_ratio,
        threshold=config.threshold,
        threshold_crossed=threshold_crossed,
        slippage_adjusted_amount_out=slippage_adjusted_amount_out,
        slippage_adjusted_gross_profit=slippage_adjusted_gross_profit,
        slippage_adjusted_profit_ratio=slippage_adjusted_profit_ratio,
        slippage_adjusted_threshold_crossed=slippage_adjusted_threshold_crossed,
        gas_estimate_wei=config.gas_estimate_wei,
        slippage_bps=config.slippage_bps,
        quote_block=config.quote_block,
        current_block=config.current_block,
        stale_state=stale_state,
    )


def _add_pool_edges(
    graph: nx.MultiDiGraph,
    *,
    metadata: CurvePoolMetadata,
    tokens: tuple[str, ...],
    underlying: bool,
) -> None:
    for coin_index_in, token_in in enumerate(tokens):
        for coin_index_out, token_out in enumerate(tokens):
            if coin_index_in == coin_index_out:
                continue
            hop = RouteHop(
                pool_address=metadata.address,
                pool_name=metadata.name,
                token_in=token_in,
                token_out=token_out,
                coin_index_in=coin_index_in,
                coin_index_out=coin_index_out,
                underlying=underlying,
            )
            graph.add_edge(token_in, token_out, hop=hop)
