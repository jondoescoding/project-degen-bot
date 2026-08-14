import importlib.util
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from degenbot.curve.health import evaluate_monitor_health
from degenbot.curve.monitor import MonitorEventStore


def _load_curve_monitor_health():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "curve_monitor_health.py"
    spec = importlib.util.spec_from_file_location("curve_monitor_health_script", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _record(*, timestamp: str, event: str = "curve_monitor_candidate") -> dict[str, object]:
    return {
        "event": event,
        "timestamp": timestamp,
        "mode": "fork",
        "dry_run": True,
        "accepted": False,
        "reason": "test",
        "net_profit_raw": 0,
    }


def test_health_is_ok_when_events_are_fresh_and_services_active(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    now = datetime(2026, 6, 28, 18, 0, tzinfo=UTC)
    store = MonitorEventStore(db_path)
    store.initialize()
    store.save(_record(timestamp=(now - timedelta(seconds=30)).isoformat()))

    health = evaluate_monitor_health(
        db_path=db_path,
        max_event_age_seconds=180,
        telegram_enabled=True,
        service_states={"curve-stable-monitor.service": "active"},
        now=now,
    )

    assert health.ok is True
    assert health.reason == "ok"
    assert health.latest_event_age_seconds == 30
    assert health.to_record()["event"] == "curve_monitor_health"


def test_health_treats_missing_telegram_as_warning_only(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    now = datetime(2026, 6, 28, 18, 0, tzinfo=UTC)
    store = MonitorEventStore(db_path)
    store.initialize()
    store.save(_record(timestamp=now.isoformat()))

    health = evaluate_monitor_health(
        db_path=db_path,
        max_event_age_seconds=180,
        telegram_enabled=False,
        service_states={"curve-stable-monitor.service": "active"},
        now=now,
    )

    assert health.ok is True
    assert health.reason == "ok;telegram_disabled"


def test_health_fails_when_kill_switch_file_exists(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    kill_switch_file = tmp_path / "curve-monitor.kill"
    kill_switch_file.write_text("stop\n", encoding="utf-8")
    now = datetime(2026, 6, 28, 18, 0, tzinfo=UTC)
    store = MonitorEventStore(db_path)
    store.initialize()
    store.save(_record(timestamp=now.isoformat()))

    health = evaluate_monitor_health(
        db_path=db_path,
        max_event_age_seconds=180,
        telegram_enabled=True,
        service_states={"curve-stable-monitor.service": "active"},
        kill_switch_file=kill_switch_file,
        now=now,
    )

    assert health.ok is False
    assert "kill_switch_enabled" in health.reason
    assert health.kill_switch_active is True
    assert health.to_record()["kill_switch_file"] == str(kill_switch_file)


def test_health_fails_when_events_are_stale(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    now = datetime(2026, 6, 28, 18, 0, tzinfo=UTC)
    store = MonitorEventStore(db_path)
    store.initialize()
    store.save(_record(timestamp=(now - timedelta(seconds=300)).isoformat()))

    health = evaluate_monitor_health(
        db_path=db_path,
        max_event_age_seconds=180,
        telegram_enabled=True,
        service_states={"curve-stable-monitor.service": "active"},
        now=now,
    )

    assert health.ok is False
    assert "stale_events" in health.reason


def test_health_fails_with_recent_errors_and_inactive_services(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    now = datetime(2026, 6, 28, 18, 0, tzinfo=UTC)
    store = MonitorEventStore(db_path)
    store.initialize()
    store.save(_record(timestamp=now.isoformat(), event="curve_monitor_error"))

    health = evaluate_monitor_health(
        db_path=db_path,
        max_event_age_seconds=180,
        telegram_enabled=True,
        service_states={
            "curve-stable-monitor.service": "failed",
            "curve-monitor-frontend.service": "active",
        },
        now=now,
    )

    assert health.ok is False
    assert "recent_errors" in health.reason
    assert "inactive_services:curve-stable-monitor.service" in health.reason


def test_health_handles_missing_database(tmp_path):
    health = evaluate_monitor_health(
        db_path=tmp_path / "missing.db",
        max_event_age_seconds=180,
        telegram_enabled=False,
        service_states={},
        now=datetime(2026, 6, 28, 18, 0, tzinfo=UTC),
    )

    assert health.ok is False
    assert "no_events" in health.reason


def test_health_record_is_store_compatible(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    store = MonitorEventStore(db_path)
    store.initialize()
    health = evaluate_monitor_health(
        db_path=db_path,
        max_event_age_seconds=180,
        telegram_enabled=False,
        service_states={},
        now=datetime(2026, 6, 28, 18, 0, tzinfo=UTC),
    )

    store.save(health.to_record())

    with sqlite3.connect(db_path) as connection:
        row = connection.execute("SELECT payload_json FROM curve_monitor_events").fetchone()
    payload = json.loads(row[0])
    assert payload["event"] == "curve_monitor_health"


def test_health_cli_supports_attention_only_telegram_flag():
    module = _load_curve_monitor_health()

    args = module.build_arg_parser().parse_args(["--send-telegram-on-attention"])

    assert args.send_telegram is False
    assert args.send_telegram_on_attention is True
