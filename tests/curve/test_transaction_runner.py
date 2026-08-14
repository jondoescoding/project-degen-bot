import json
import sqlite3
from pathlib import Path

import pytest

from degenbot.curve.transaction_runner import (
    CurveTransactionRunnerError,
    build_attempt_record,
    load_runner_candidate,
    require_local_fork_rpc,
    save_attempt_record,
    validate_runner_candidate,
)


def _init_db(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE curve_monitor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                mode TEXT NOT NULL,
                dry_run INTEGER NOT NULL,
                accepted INTEGER NOT NULL,
                reason TEXT NOT NULL,
                net_profit_raw INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            )
            """
        )


def _insert_record(path: Path, record: dict[str, object]) -> int:
    with sqlite3.connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO curve_monitor_events (
                created_at,
                event_type,
                mode,
                dry_run,
                accepted,
                reason,
                net_profit_raw,
                payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["timestamp"],
                record["event"],
                record["mode"],
                int(bool(record["dry_run"])),
                int(bool(record.get("accepted"))),
                str(record.get("reason", "")),
                int(record.get("net_profit_raw", 0)),
                json.dumps(record, sort_keys=True),
            ),
        )
        return int(cursor.lastrowid)


def _simulation_record(**overrides) -> dict[str, object]:
    record = {
        "event": "curve_fork_simulation",
        "timestamp": "2026-06-28T20:00:00Z",
        "mode": "fork",
        "dry_run": True,
        "accepted": True,
        "reason": "simulation_passed",
        "net_profit_raw": 100,
        "executor_payload_supported": True,
        "executor_swap_calls": [
            {
                "data": "0x1234",
                "approval_token": "0x0000000000000000000000000000000000000001",
            }
        ],
        "route": [
            {
                "pool_name": "3pool",
                "underlying": False,
            }
        ],
    }
    record.update(overrides)
    return record


def test_require_local_fork_rpc_allows_loopback_urls():
    require_local_fork_rpc("http://127.0.0.1:8545")
    require_local_fork_rpc("http://localhost:8545")


def test_require_local_fork_rpc_rejects_remote_urls():
    with pytest.raises(CurveTransactionRunnerError, match="localhost RPC"):
        require_local_fork_rpc("https://ethereum.publicnode.com")


def test_validate_runner_candidate_requires_passed_simulation():
    record = _simulation_record(accepted=False, reason="simulation_net_profit_below_minimum")

    with pytest.raises(CurveTransactionRunnerError, match="source_simulation_not_accepted"):
        validate_runner_candidate(record)


def test_load_runner_candidate_selects_latest_accepted_supported_simulation(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    _init_db(db_path)
    _insert_record(db_path, _simulation_record(accepted=False))
    selected_id = _insert_record(db_path, _simulation_record(net_profit_raw=200))

    candidate = load_runner_candidate(db_path=db_path)

    assert candidate.event_id == selected_id
    assert candidate.record["net_profit_raw"] == 200


def test_load_runner_candidate_rejects_specific_unpassed_event(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    _init_db(db_path)
    event_id = _insert_record(db_path, _simulation_record(accepted=False))

    with pytest.raises(CurveTransactionRunnerError, match="source_simulation_not_accepted"):
        load_runner_candidate(db_path=db_path, event_id=event_id)


def test_save_attempt_record_persists_runner_event(tmp_path):
    db_path = tmp_path / "curve-monitor.db"
    _init_db(db_path)
    source_record = _simulation_record()
    record = build_attempt_record(
        source_event_id=1,
        source_record=source_record,
        runner_status="broadcast_confirmed",
        runner_reason="no_revert",
        runner_result={"transaction_hash": "0xabc"},
        broadcast=True,
        attempt_count=1,
        max_retries=2,
        caller="0x0000000000000000000000000000000000000001",
        nonce_before=1,
        nonce_after=2,
        gas_price_wei=10,
        max_gas_price_wei=100,
    )

    save_attempt_record(db_path=db_path, record=record)

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            "SELECT event_type, accepted, reason, payload_json FROM curve_monitor_events"
        ).fetchone()
    payload = json.loads(row[3])
    assert row[:3] == ("curve_transaction_attempt", 1, "broadcast_confirmed")
    assert payload["real_mainnet_execution"] is False
    assert payload["nonce_before"] == 1
    assert payload["nonce_after"] == 2
