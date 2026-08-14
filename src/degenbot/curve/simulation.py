from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from degenbot.curve.execution_payload import (
    UnsupportedCurveExecutorPayload,
    build_curve_executor_swap_calls,
)
from degenbot.curve.route_scanner import (
    CurveRouteScannerConfig,
    RouteHop,
    RouteQuote,
    evaluate_route,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from degenbot.curve.monitor import StablecoinMonitorConfig


class SimulationQuoter(Protocol):
    def quote(
        self,
        hop: RouteHop,
        amount_in: int,
        block_identifier: int | None,
    ) -> RouteQuote: ...


def simulate_candidate_record(
    record: Mapping[str, object],
    *,
    config: StablecoinMonitorConfig,
    quoter: SimulationQuoter,
    current_block: int,
) -> dict[str, object]:
    base_record = {
        "event": "curve_fork_simulation",
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "mode": config.mode,
        "dry_run": True,
        "source_event": record.get("event"),
        "source_reason": record.get("reason"),
        "accepted": False,
        "reason": "",
        "net_profit_raw": 0,
    }

    if record.get("event") != "curve_monitor_candidate":
        return {**base_record, "reason": "not_a_candidate"}
    if record.get("mode") != "fork":
        return {**base_record, "reason": "not_fork_mode"}
    if record.get("dry_run") is not True:
        return {**base_record, "reason": "source_not_dry_run"}

    route = _route_from_record(record)
    if not route:
        return {**base_record, "reason": "missing_route"}
    if record.get("reason") == "pool_blocked":
        return {
            **base_record,
            "route": [hop.to_record() for hop in route],
            "executor_payload_supported": False,
            "executor_payload_reason": "source_pool_blocked",
            "executor_swap_calls": [],
            "amount_in": int(record.get("amount_in", 0)),
            "amount_out": int(record.get("amount_out", 0)),
            "gross_profit": int(record.get("gross_profit", 0)),
            "slippage_adjusted_gross_profit": int(record.get("slippage_adjusted_gross_profit", 0)),
            "flash_loan_fee_raw": int(record.get("flash_loan_fee_raw", 0)),
            "gas_cost_token_raw": int(record.get("gas_cost_token_raw", 0)),
            "net_profit_raw": int(record.get("net_profit_raw", 0)),
            "reason": "source_pool_blocked",
            "quote_block": int(record.get("quote_block", 0)),
            "current_block": current_block,
            "stale_state": bool(record.get("stale_state", False)),
            "source_net_profit_raw": int(record.get("net_profit_raw", 0)),
        }

    amount_in = int(record["amount_in"])
    simulation_config = CurveRouteScannerConfig(
        amount_in=amount_in,
        threshold=config.threshold,
        gas_estimate_wei=config.gas_estimate_wei,
        slippage_bps=config.slippage_bps,
        quote_block=current_block,
        current_block=current_block,
        max_stale_blocks=config.max_stale_blocks,
    )
    result = evaluate_route(route, quoter=quoter, config=simulation_config)
    flash_loan_fee_raw = config.flash_loan_fee(result.amount_in)
    simulated_net_profit_raw = (
        result.slippage_adjusted_gross_profit - flash_loan_fee_raw - config.gas_cost_token_raw
    )
    passed = simulated_net_profit_raw >= config.min_net_profit_raw and not result.stale_state
    reason = "simulation_passed" if passed else "simulation_net_profit_below_minimum"
    if result.stale_state:
        reason = "simulation_stale_state"
    try:
        executor_swap_calls = [
            call.to_record()
            for call in build_curve_executor_swap_calls(
                result.quotes,
                slippage_bps=config.slippage_bps,
            )
        ]
        executor_payload_supported = True
        executor_payload_reason = "supported"
    except (UnsupportedCurveExecutorPayload, ValueError) as exc:
        executor_swap_calls = []
        executor_payload_supported = False
        executor_payload_reason = str(exc)
        passed = False
        reason = "executor_payload_unsupported"

    return {
        **base_record,
        "route": [hop.to_record() for hop in route],
        "executor_payload_supported": executor_payload_supported,
        "executor_payload_reason": executor_payload_reason,
        "executor_swap_calls": executor_swap_calls,
        "amount_in": result.amount_in,
        "amount_out": result.amount_out,
        "gross_profit": result.gross_profit,
        "slippage_adjusted_gross_profit": result.slippage_adjusted_gross_profit,
        "flash_loan_fee_raw": flash_loan_fee_raw,
        "gas_cost_token_raw": config.gas_cost_token_raw,
        "net_profit_raw": simulated_net_profit_raw,
        "accepted": passed,
        "reason": reason,
        "quote_block": result.quote_block,
        "current_block": result.current_block,
        "stale_state": result.stale_state,
        "source_net_profit_raw": int(record.get("net_profit_raw", 0)),
    }


def _route_from_record(record: Mapping[str, object]) -> tuple[RouteHop, ...]:
    raw_route = record.get("route", ())
    if not isinstance(raw_route, list | tuple):
        return ()

    route: list[RouteHop] = []
    for hop in raw_route:
        if not isinstance(hop, dict):
            return ()
        try:
            route.append(
                RouteHop(
                    pool_address=str(hop["pool_address"]),
                    pool_name=str(hop.get("pool_name", "")),
                    token_in=str(hop["token_in"]),
                    token_out=str(hop["token_out"]),
                    coin_index_in=int(hop["coin_index_in"]),
                    coin_index_out=int(hop["coin_index_out"]),
                    underlying=bool(hop["underlying"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            return ()
    return tuple(route)
