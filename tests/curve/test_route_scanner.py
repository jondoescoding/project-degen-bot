from decimal import Decimal

from degenbot.curve.discovery import CurvePoolMetadata
from degenbot.curve.route_scanner import (
    CurveRouteScannerConfig,
    RouteHop,
    RouteQuote,
    build_token_graph,
    evaluate_route,
    find_two_hop_cycles,
)

DAI = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
POOL_A = "0x1111111111111111111111111111111111111111"
POOL_B = "0x2222222222222222222222222222222222222222"
LP_TOKEN = "0x3333333333333333333333333333333333333333"


def pool_metadata(address: str) -> CurvePoolMetadata:
    return CurvePoolMetadata(
        address=address,
        name="DAI/USDC",
        coins=(DAI, USDC),
        underlying_coins=(DAI, USDC),
        decimals=(18, 6),
        underlying_decimals=(18, 6),
        balances=(10**18, 1_000_000),
        underlying_balances=(10**18, 1_000_000),
        lp_token=LP_TOKEN,
        asset_type=0,
        is_meta=False,
        registry_source="metaregistry",
        registry_handlers=(),
    )


class FakeQuoter:
    def __init__(self, quotes: dict[tuple[str, str, str, int], int]):
        self.quotes = quotes
        self.calls: list[tuple[str, str, str, int]] = []

    def quote(self, hop: RouteHop, amount_in: int, block_identifier: int | None) -> RouteQuote:
        del block_identifier
        key = (hop.pool_address, hop.token_in, hop.token_out, amount_in)
        self.calls.append(key)
        return RouteQuote(hop=hop, amount_in=amount_in, amount_out=self.quotes[key])


def test_build_token_graph_adds_bidirectional_pool_edges():
    graph = build_token_graph([pool_metadata(POOL_A)])

    assert graph.has_edge(DAI, USDC)
    assert graph.has_edge(USDC, DAI)
    dai_to_usdc = next(iter(graph.get_edge_data(DAI, USDC).values()))["hop"]
    usdc_to_dai = next(iter(graph.get_edge_data(USDC, DAI).values()))["hop"]
    assert dai_to_usdc == RouteHop(
        pool_address=POOL_A,
        pool_name="DAI/USDC",
        token_in=DAI,
        token_out=USDC,
        coin_index_in=0,
        coin_index_out=1,
        underlying=False,
    )
    assert usdc_to_dai.coin_index_in == 1
    assert usdc_to_dai.coin_index_out == 0


def test_build_token_graph_adds_underlying_edges_when_underlying_differs():
    metadata = CurvePoolMetadata(
        address=POOL_A,
        name="wrapped",
        coins=(
            "0x4444444444444444444444444444444444444444",
            "0x5555555555555555555555555555555555555555",
        ),
        underlying_coins=(DAI, USDC),
        decimals=(18, 6),
        underlying_decimals=(18, 6),
        balances=(10**18, 1_000_000),
        underlying_balances=(10**18, 1_000_000),
        lp_token=LP_TOKEN,
        asset_type=0,
        is_meta=False,
        registry_source="metaregistry",
        registry_handlers=(),
    )

    graph = build_token_graph([metadata])
    hop = next(iter(graph.get_edge_data(DAI, USDC).values()))["hop"]

    assert hop.underlying is True
    assert hop.coin_index_in == 0
    assert hop.coin_index_out == 1


def test_find_two_hop_cycles_uses_different_pools():
    graph = build_token_graph([pool_metadata(POOL_A), pool_metadata(POOL_B)])

    routes = find_two_hop_cycles(graph, start_token=DAI, via_token=USDC)

    assert len(routes) == 2
    assert all(route[0].pool_address != route[1].pool_address for route in routes)


def test_evaluate_route_reports_profitable_threshold_crossing():
    route = (
        RouteHop(POOL_A, "A", DAI, USDC, 0, 1, underlying=False),
        RouteHop(POOL_B, "B", USDC, DAI, 1, 0, underlying=False),
    )
    quoter = FakeQuoter({
        (POOL_A, DAI, USDC, 100): 105,
        (POOL_B, USDC, DAI, 105): 110,
    })
    config = CurveRouteScannerConfig(
        amount_in=100,
        threshold=Decimal("1.01"),
        gas_estimate_wei=12_345,
        slippage_bps=25,
        quote_block=123,
        current_block=123,
        max_stale_blocks=2,
    )

    result = evaluate_route(route, quoter=quoter, config=config)

    assert result.amount_out == 110
    assert result.gross_profit == 10
    assert result.profit_ratio == Decimal("1.1")
    assert result.threshold_crossed is True
    assert result.slippage_adjusted_amount_out == 109
    assert result.slippage_adjusted_gross_profit == 9
    assert result.slippage_adjusted_profit_ratio == Decimal("1.09")
    assert result.slippage_adjusted_threshold_crossed is True
    assert result.stale_state is False
    assert result.to_record()["threshold_status"] == "crossed"
    assert quoter.calls == [
        (POOL_A, DAI, USDC, 100),
        (POOL_B, USDC, DAI, 105),
    ]


def test_evaluate_route_emits_structured_record_when_not_profitable():
    route = (
        RouteHop(POOL_A, "A", DAI, USDC, 0, 1, underlying=False),
        RouteHop(POOL_B, "B", USDC, DAI, 1, 0, underlying=False),
    )
    quoter = FakeQuoter({
        (POOL_A, DAI, USDC, 100): 98,
        (POOL_B, USDC, DAI, 98): 99,
    })
    config = CurveRouteScannerConfig(
        amount_in=100,
        threshold=Decimal("1.01"),
        gas_estimate_wei=0,
        slippage_bps=0,
        quote_block=10,
        current_block=14,
        max_stale_blocks=2,
    )

    record = evaluate_route(route, quoter=quoter, config=config).to_record()

    assert record["event"] == "curve_route_candidate"
    assert record["dry_run"] is True
    assert record["threshold_crossed"] is False
    assert record["threshold_status"] == "below"
    assert record["gross_profit"] == -1
    assert record["stale_state"] is True
    assert record["slippage_adjusted_amount_out"] == 99
    assert record["slippage_adjusted_gross_profit"] == -1
    assert record["slippage_adjusted_profit_ratio"] == "0.99"
    assert record["slippage_adjusted_threshold_crossed"] is False
    assert record["slippage_adjusted_threshold_status"] == "below"
    assert record["hops"][0]["pool_address"] == POOL_A
