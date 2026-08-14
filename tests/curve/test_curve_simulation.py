from decimal import Decimal

from degenbot.curve.monitor import StablecoinMonitorConfig
from degenbot.curve.route_scanner import RouteHop, RouteQuote
from degenbot.curve.simulation import simulate_candidate_record

DAI = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
AAVE_POOL = "0xDeBF20617708857ebe4F679508E7b7863a8A8EeE"
POOL_A = "0x1111111111111111111111111111111111111111"
POOL_B = "0x2222222222222222222222222222222222222222"


class FakeSimulationQuoter:
    def __init__(self, amounts_out: tuple[int, ...]) -> None:
        self.amounts_out = list(amounts_out)

    def quote(self, hop: RouteHop, amount_in: int, block_identifier: int | None) -> RouteQuote:
        del block_identifier
        return RouteQuote(hop=hop, amount_in=amount_in, amount_out=self.amounts_out.pop(0))


def config(tmp_path, **overrides) -> StablecoinMonitorConfig:
    values = {
        "chain_id": 1,
        "rpc_url": "http://127.0.0.1:8545",
        "db_path": tmp_path / "curve-monitor.db",
        "threshold": Decimal("1.0001"),
        "slippage_bps": 0,
        "flash_loan_fee_bps": 5,
        "gas_cost_token_raw": 0,
        "min_net_profit_raw": 50,
        "allowed_tokens": {"DAI": DAI, "USDC": USDC},
    }
    values.update(overrides)
    return StablecoinMonitorConfig(**values)


def candidate_record(**overrides) -> dict[str, object]:
    record = {
        "event": "curve_monitor_candidate",
        "timestamp": "2026-06-28T16:40:36Z",
        "mode": "fork",
        "dry_run": True,
        "amount_in": 10_000,
        "net_profit_raw": 100,
        "reason": "net_profit_above_minimum",
        "route": [
            {
                "pool_address": POOL_A,
                "pool_name": "3pool",
                "token_in": DAI,
                "token_out": USDC,
                "coin_index_in": 0,
                "coin_index_out": 1,
                "underlying": False,
            },
            {
                "pool_address": POOL_B,
                "pool_name": "aave",
                "token_in": USDC,
                "token_out": DAI,
                "coin_index_in": 1,
                "coin_index_out": 0,
                "underlying": True,
            },
        ],
    }
    record.update(overrides)
    return record


def test_simulation_passes_profitable_candidate(tmp_path):
    simulation = simulate_candidate_record(
        candidate_record(),
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["event"] == "curve_fork_simulation"
    assert simulation["accepted"] is True
    assert simulation["reason"] == "simulation_passed"
    assert simulation["net_profit_raw"] == 95
    assert simulation["executor_payload_supported"] is True
    assert simulation["executor_payload_reason"] == "supported"
    assert simulation["executor_swap_calls"][0]["function_name"] == "exchange"
    assert simulation["executor_swap_calls"][1]["function_name"] == "exchange_underlying"
    assert simulation["executor_swap_calls"][0]["min_amount_out"] == 10_100


def test_simulation_fails_unprofitable_candidate(tmp_path):
    simulation = simulate_candidate_record(
        candidate_record(),
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_001, 10_001)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "simulation_net_profit_below_minimum"
    assert simulation["net_profit_raw"] == -4


def test_simulation_rejects_profitable_candidate_with_unsupported_executor_payload(tmp_path):
    record = candidate_record()
    route = list(record["route"])
    route[1] = {
        **route[1],
        "pool_address": AAVE_POOL,
        "pool_name": "aave",
    }
    record["route"] = route

    simulation = simulate_candidate_record(
        record,
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "executor_payload_unsupported"
    assert simulation["executor_payload_supported"] is False
    assert "aave" in simulation["executor_payload_reason"]
    assert "fork probe" in simulation["executor_payload_reason"]
    assert simulation["executor_swap_calls"] == []


def test_simulation_rejects_zero_output_executor_payload(tmp_path):
    simulation = simulate_candidate_record(
        candidate_record(),
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 0)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "executor_payload_unsupported"
    assert simulation["executor_payload_supported"] is False
    assert simulation["executor_payload_reason"] == "quote amount_out must be greater than zero"
    assert simulation["executor_swap_calls"] == []


def test_simulation_skips_executor_payload_for_blocked_pool_source(tmp_path):
    simulation = simulate_candidate_record(
        candidate_record(reason="pool_blocked"),
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "source_pool_blocked"
    assert simulation["executor_payload_supported"] is False
    assert simulation["executor_payload_reason"] == "source_pool_blocked"
    assert simulation["executor_swap_calls"] == []


def test_simulation_supports_underlying_first_hop_payload(tmp_path):
    record = candidate_record()
    route = list(record["route"])
    route[0] = {
        **route[0],
        "pool_address": POOL_B,
        "pool_name": "busd",
        "token_in": USDC,
        "token_out": DAI,
        "coin_index_in": 1,
        "coin_index_out": 0,
        "underlying": True,
    }
    route[1] = {
        **route[1],
        "pool_address": POOL_A,
        "pool_name": "3pool",
        "token_in": DAI,
        "token_out": USDC,
        "coin_index_in": 0,
        "coin_index_out": 1,
        "underlying": False,
    }
    record["route"] = route

    simulation = simulate_candidate_record(
        record,
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["accepted"] is True
    assert simulation["reason"] == "simulation_passed"
    assert simulation["executor_payload_supported"] is True
    assert simulation["executor_swap_calls"][0]["function_name"] == "exchange_underlying"
    assert simulation["executor_swap_calls"][1]["function_name"] == "exchange"


def test_simulation_rejects_non_fork_source(tmp_path):
    simulation = simulate_candidate_record(
        candidate_record(mode="mainnet"),
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "not_fork_mode"


def test_simulation_rejects_missing_route(tmp_path):
    simulation = simulate_candidate_record(
        candidate_record(route=[]),
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "missing_route"


def test_simulation_skips_non_candidate_record(tmp_path):
    simulation = simulate_candidate_record(
        {"event": "curve_monitor_started", "mode": "fork", "dry_run": True},
        config=config(tmp_path),
        quoter=FakeSimulationQuoter((10_100, 10_100)),
        current_block=200,
    )

    assert simulation["accepted"] is False
    assert simulation["reason"] == "not_a_candidate"
