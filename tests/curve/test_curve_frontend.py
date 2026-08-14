from pathlib import Path

from degenbot.curve.frontend import DashboardSettings, load_monitor_events, render_dashboard
from degenbot.curve.monitor import MonitorEventStore


def sample_record(*, accepted: bool = False) -> dict[str, object]:
    return {
        "event": "curve_monitor_candidate",
        "timestamp": "2026-06-28T16:40:36Z",
        "mode": "fork",
        "dry_run": True,
        "accepted": accepted,
        "reason": "net_profit_above_minimum" if accepted else "net_profit_below_minimum",
        "gross_profit": 100,
        "net_profit_raw": 80 if accepted else -50,
        "route": [
            {"pool_name": "3pool", "pool_address": "0x111"},
            {"pool_name": "aave", "pool_address": "0x222"},
        ],
    }


def sample_health(*, accepted: bool = True, kill_switch_active: bool = False) -> dict[str, object]:
    return {
        "event": "curve_monitor_health",
        "timestamp": "2026-06-28T16:41:00Z",
        "mode": "fork",
        "dry_run": True,
        "accepted": accepted,
        "reason": "ok" if accepted else "kill_switch_enabled",
        "net_profit_raw": 0,
        "latest_event_type": "curve_fork_simulation",
        "latest_event_age_seconds": 12,
        "recent_error_count": 0,
        "kill_switch_active": kill_switch_active,
        "telegram_enabled": True,
    }


def dashboard_settings(tmp_path: Path) -> DashboardSettings:
    return DashboardSettings(
        db_path=tmp_path / "curve-monitor.db",
        mode="fork",
        dry_run=True,
        fork_rpc_url="http://127.0.0.1:8545",
    )


def test_render_dashboard_feed_shows_summary_and_candidate(tmp_path):
    html = render_dashboard(
        [sample_health(), sample_record(accepted=True), sample_record(accepted=False)],
        settings=dashboard_settings(tmp_path),
    )

    assert "Curve Monitor" in html
    assert "Dry-run stablecoin arbitrage feed" in html
    assert "health ok" in html
    assert "kill switch inactive" in html
    assert "telegram enabled" in html
    assert "1 accepted" in html
    assert "1 rejected" in html
    assert "3pool -&gt; aave" in html
    assert "net 80" in html
    assert "reason ok | latest curve_fork_simulation | age 12s" in html


def test_render_dashboard_opportunities_filters_to_candidates(tmp_path):
    records = [
        sample_record(),
        {
            "event": "curve_monitor_started",
            "timestamp": "2026-06-28T16:40:00Z",
            "mode": "fork",
            "dry_run": True,
            "accepted": False,
            "reason": "started",
            "net_profit_raw": 0,
        },
    ]

    html = render_dashboard(
        records,
        settings=dashboard_settings(tmp_path),
        active_view="opportunities",
    )

    assert "curve monitor candidate" in html
    assert "curve monitor started" not in html


def test_render_dashboard_settings_labels_real_execution_disabled(tmp_path):
    html = render_dashboard(
        [sample_health(accepted=False, kill_switch_active=True)],
        settings=dashboard_settings(tmp_path),
        active_view="settings",
    )

    assert "real execution" in html
    assert "disabled" in html
    assert "http://127.0.0.1:8545" in html
    assert "transaction runner" in html
    assert "fork-only; requires simulation_passed" in html
    assert "health" in html
    assert "attention" in html
    assert "kill switch" in html
    assert "active" in html


def test_render_dashboard_runs_includes_transaction_attempts(tmp_path):
    transaction_attempt = {
        "event": "curve_transaction_attempt",
        "timestamp": "2026-06-28T17:00:00Z",
        "mode": "fork",
        "dry_run": True,
        "accepted": False,
        "reason": "broadcast_reverted_fail_closed",
        "net_profit_raw": -1,
        "source_event_id": 18,
        "broadcast": True,
        "runner_status": "broadcast_reverted_fail_closed",
        "runner_result": {
            "receipt_status": 0,
            "transaction_hash": "0xabc",
        },
        "route": [
            {"pool_name": "busd", "pool_address": "0x111"},
            {"pool_name": "3pool", "pool_address": "0x222"},
        ],
    }

    html = render_dashboard(
        [transaction_attempt, sample_record()],
        settings=dashboard_settings(tmp_path),
        active_view="runs",
    )

    assert "curve transaction attempt" in html
    assert "busd -&gt; 3pool" in html
    assert "source 18" in html
    assert "status broadcast_reverted_fail_closed" in html
    assert "receipt 0" in html
    assert "tx 0xabc" in html
    assert "real execution disabled" in html
    assert "curve monitor candidate" not in html


def test_render_dashboard_runs_shows_simulation_payload_status(tmp_path):
    simulation = {
        "event": "curve_fork_simulation",
        "timestamp": "2026-06-28T17:00:00Z",
        "mode": "fork",
        "dry_run": True,
        "accepted": False,
        "reason": "simulation_net_profit_below_minimum",
        "net_profit_raw": -1,
        "executor_payload_supported": True,
        "route": [{"pool_name": "3pool", "pool_address": "0x111"}],
    }

    html = render_dashboard(
        [simulation],
        settings=dashboard_settings(tmp_path),
        active_view="runs",
    )

    assert "curve fork simulation" in html
    assert "payload supported" in html
    assert "net -1" in html


def test_load_monitor_events_reads_store_payloads(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    store = MonitorEventStore(db_path)
    store.initialize()
    record = sample_record(accepted=True)
    store.save(record)

    assert load_monitor_events(db_path) == (record,)


def test_load_monitor_events_always_includes_latest_health(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    store = MonitorEventStore(db_path)
    store.initialize()
    health = sample_health()
    store.save(health)
    for index in range(3):
        record = sample_record()
        record["timestamp"] = f"2026-06-28T16:4{index}:00Z"
        store.save(record)

    records = load_monitor_events(db_path, limit=2)

    assert health in records
    assert len(records) == 3
