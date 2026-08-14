import json
import sqlite3
from decimal import Decimal

from degenbot.curve.monitor import (
    MonitorEventStore,
    StablecoinMonitorConfig,
    build_error_record,
    build_monitor_event,
    format_telegram_event,
)
from degenbot.curve.route_scanner import RouteHop, RouteQuote, RouteScanResult

DAI = "0x6B175474E89094C44Da98b954EedeAC495271d0F"
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
POOL_A = "0x1111111111111111111111111111111111111111"
POOL_B = "0x2222222222222222222222222222222222222222"


def monitor_config(tmp_path, **overrides) -> StablecoinMonitorConfig:
    values = {
        "chain_id": 1,
        "rpc_url": "http://127.0.0.1:8545",
        "db_path": tmp_path / "curve-monitor.db",
        "allowed_tokens": {"DAI": DAI, "USDC": USDC},
        "min_net_profit_raw": 1,
    }
    values.update(overrides)
    return StablecoinMonitorConfig(**values)


def scan_result(
    *,
    gross_profit: int = 120,
    slippage_adjusted_gross_profit: int = 100,
    gas_estimate_wei: int = 1_000,
    slippage_bps: int = 25,
    stale_state: bool = False,
) -> RouteScanResult:
    route = (
        RouteHop(POOL_A, "3pool", DAI, USDC, 0, 1, underlying=False),
        RouteHop(POOL_B, "aave", USDC, DAI, 1, 0, underlying=True),
    )
    return RouteScanResult(
        route=route,
        quotes=(
            RouteQuote(hop=route[0], amount_in=10_000, amount_out=10_060),
            RouteQuote(hop=route[1], amount_in=10_060, amount_out=10_120),
        ),
        amount_in=10_000,
        amount_out=10_000 + gross_profit,
        gross_profit=gross_profit,
        profit_ratio=Decimal("1.012"),
        threshold=Decimal("1.0001"),
        threshold_crossed=True,
        slippage_adjusted_amount_out=10_000 + slippage_adjusted_gross_profit,
        slippage_adjusted_gross_profit=slippage_adjusted_gross_profit,
        slippage_adjusted_profit_ratio=Decimal("1.01"),
        slippage_adjusted_threshold_crossed=True,
        gas_estimate_wei=gas_estimate_wei,
        slippage_bps=slippage_bps,
        quote_block=100,
        current_block=103 if stale_state else 100,
        stale_state=stale_state,
    )


def test_monitor_event_accepts_profitable_dry_run_candidate(tmp_path):
    config = monitor_config(
        tmp_path,
        flash_loan_fee_bps=5,
        gas_cost_token_raw=10,
        min_net_profit_raw=50,
    )

    record = build_monitor_event(scan_result(), config=config).to_record()

    assert record["event"] == "curve_monitor_candidate"
    assert record["dry_run"] is True
    assert record["mode"] == "fork"
    assert record["flash_loan_fee_raw"] == 5
    assert record["net_profit_raw"] == 85
    assert record["accepted"] is True
    assert record["reason"] == "net_profit_above_minimum"


def test_monitor_event_rejects_unprofitable_candidate(tmp_path):
    config = monitor_config(tmp_path, min_net_profit_raw=200)

    record = build_monitor_event(scan_result(), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "net_profit_below_minimum"


def test_monitor_event_rejects_stale_state(tmp_path):
    config = monitor_config(tmp_path)

    record = build_monitor_event(scan_result(stale_state=True), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "stale_state"


def test_monitor_event_rejects_high_gas(tmp_path):
    config = monitor_config(tmp_path, max_gas_wei=1_000)

    record = build_monitor_event(scan_result(gas_estimate_wei=1_001), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "gas_above_limit"


def test_monitor_event_rejects_high_slippage(tmp_path):
    config = monitor_config(tmp_path, max_slippage_bps=10)

    record = build_monitor_event(scan_result(slippage_bps=25), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "slippage_above_limit"


def test_monitor_event_rejects_when_kill_switch_enabled(tmp_path):
    config = monitor_config(tmp_path, kill_switch_enabled=True)

    record = build_monitor_event(scan_result(), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "kill_switch_enabled"


def test_monitor_event_rejects_when_kill_switch_file_exists(tmp_path):
    kill_switch_file = tmp_path / "curve-monitor.kill"
    kill_switch_file.write_text("stop\n", encoding="utf-8")
    config = monitor_config(tmp_path, kill_switch_file=kill_switch_file)

    record = build_monitor_event(scan_result(), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "kill_switch_enabled"


def test_monitor_event_rejects_blocked_pool(tmp_path):
    config = monitor_config(tmp_path, blocked_pools=frozenset({POOL_B}))

    record = build_monitor_event(scan_result(), config=config).to_record()

    assert record["accepted"] is False
    assert record["reason"] == "pool_blocked"


def test_monitor_store_persists_recent_records(tmp_path):
    config = monitor_config(tmp_path)
    store = MonitorEventStore(config.db_path)
    store.initialize()
    record = build_monitor_event(scan_result(), config=config).to_record()

    event_id = store.save(record)

    assert event_id == 1
    assert store.recent(limit=1) == (record,)


def test_monitor_store_clamps_large_net_profit_index_but_preserves_payload(tmp_path):
    config = monitor_config(tmp_path)
    store = MonitorEventStore(config.db_path)
    store.initialize()
    record = build_monitor_event(scan_result(), config=config).to_record()
    huge_profit = 10**40
    record["net_profit_raw"] = huge_profit

    store.save(record)

    with sqlite3.connect(config.db_path) as connection:
        row = connection.execute(
            "SELECT net_profit_raw, payload_json FROM curve_monitor_events"
        ).fetchone()
    assert row[0] == 2**63 - 1
    assert json.loads(row[1])["net_profit_raw"] == huge_profit


def test_format_telegram_event_is_short_and_labels_mode(tmp_path):
    config = monitor_config(tmp_path)
    record = build_monitor_event(scan_result(), config=config).to_record()

    message = format_telegram_event(record)

    assert "[fork] accepted Curve candidate" in message
    assert "route: 3pool -> aave" in message
    assert "net:" in message


def test_format_telegram_event_labels_fork_simulation(tmp_path):
    config = monitor_config(tmp_path)
    candidate = build_monitor_event(scan_result(), config=config).to_record()
    simulation = {
        **candidate,
        "event": "curve_fork_simulation",
        "accepted": False,
        "reason": "simulation_net_profit_below_minimum",
        "executor_payload_supported": True,
    }

    message = format_telegram_event(simulation)

    assert "[fork] fork simulation failed" in message
    assert "payload: supported" in message
    assert "reason: simulation_net_profit_below_minimum" in message


def test_format_telegram_event_labels_transaction_attempt(tmp_path):
    config = monitor_config(tmp_path)
    candidate = build_monitor_event(scan_result(), config=config).to_record()
    transaction_attempt = {
        **candidate,
        "event": "curve_transaction_attempt",
        "reason": "broadcast_reverted_fail_closed",
        "runner_status": "broadcast_reverted_fail_closed",
        "broadcast": True,
        "runner_result": {
            "receipt_status": 0,
            "transaction_hash": "0xabc",
        },
    }

    message = format_telegram_event(transaction_attempt)

    assert "[fork] fork transaction attempt" in message
    assert "status: broadcast_reverted_fail_closed" in message
    assert "broadcast: true" in message
    assert "receipt: 0" in message
    assert "tx: 0xabc" in message


def test_format_telegram_event_labels_lifecycle_event():
    message = format_telegram_event({
        "event": "curve_monitor_started",
        "mode": "fork",
        "dry_run": True,
        "reason": "started",
        "accepted": False,
        "net_profit_raw": 0,
    })

    assert "[fork] Curve monitor started" in message
    assert "dry-run: true" in message


def test_error_record_captures_rpc_failure_shape(tmp_path):
    config = monitor_config(tmp_path)
    error = TimeoutError("RPC timed out")

    record = build_error_record(
        config=config,
        error=error,
        context={"start": "DAI", "via": "USDC"},
    )

    assert record["event"] == "curve_monitor_error"
    assert record["dry_run"] is True
    assert record["accepted"] is False
    assert record["error_type"] == "TimeoutError"
    assert record["context"] == {"start": "DAI", "via": "USDC"}


def test_format_telegram_event_labels_error(tmp_path):
    config = monitor_config(tmp_path)
    error = TimeoutError("RPC timed out")
    record = build_error_record(
        config=config,
        error=error,
        context={"start": "DAI", "via": "USDC"},
    )

    message = format_telegram_event(record)

    assert "[fork] Curve monitor error" in message
    assert "type: TimeoutError" in message
    assert "detail: RPC timed out" in message


def test_format_telegram_event_labels_health():
    message = format_telegram_event({
        "event": "curve_monitor_health",
        "mode": "fork",
        "dry_run": True,
        "accepted": True,
        "reason": "ok;telegram_disabled",
        "latest_event_age_seconds": 60,
        "recent_error_count": 0,
        "kill_switch_active": False,
        "telegram_enabled": False,
        "net_profit_raw": 0,
    })

    assert "[fork] Curve monitor health ok" in message
    assert "reason: ok;telegram_disabled" in message
    assert "latest age: 60s" in message
    assert "kill switch: inactive" in message
    assert "telegram: disabled" in message
