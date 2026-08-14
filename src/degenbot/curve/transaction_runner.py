from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from degenbot.curve.monitor import sqlite_int64

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


class CurveTransactionRunnerError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class RunnerSourceCandidate:
    event_id: int
    record: dict[str, object]


def require_local_fork_rpc(rpc_url: str) -> None:
    parsed = urlparse(rpc_url)
    if parsed.scheme not in {"http", "https"}:
        msg = f"transaction runner RPC must be HTTP(S), got: {rpc_url}"
        raise CurveTransactionRunnerError(msg)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        msg = "transaction runner is fork-only and requires a localhost RPC URL"
        raise CurveTransactionRunnerError(msg)


def load_runner_candidate(*, db_path: Path, event_id: int | None = None) -> RunnerSourceCandidate:
    query: str
    params: tuple[object, ...]
    if event_id is None:
        query = """
            SELECT id, payload_json
            FROM curve_monitor_events
            WHERE event_type = 'curve_fork_simulation'
              AND accepted = 1
              AND json_extract(payload_json, '$.executor_payload_supported') = 1
              AND json_extract(payload_json, '$.executor_swap_calls[0].data') IS NOT NULL
              AND json_extract(payload_json, '$.executor_swap_calls[0].approval_token') IS NOT NULL
            ORDER BY id DESC
            LIMIT 1
            """
        params = ()
    else:
        query = """
            SELECT id, payload_json
            FROM curve_monitor_events
            WHERE id = ?
            """
        params = (event_id,)

    with sqlite3.connect(db_path) as connection:
        row = connection.execute(query, params).fetchone()
    if row is None:
        msg = "no accepted fork simulation candidate with executor calls found"
        raise CurveTransactionRunnerError(msg)

    candidate = RunnerSourceCandidate(event_id=int(row[0]), record=json.loads(row[1]))
    validate_runner_candidate(candidate.record)
    return candidate


def validate_runner_candidate(record: Mapping[str, object]) -> None:
    checks = (
        (record.get("event") == "curve_fork_simulation", "source_not_fork_simulation"),
        (record.get("mode") == "fork", "source_not_fork_mode"),
        (record.get("dry_run") is True, "source_not_dry_run"),
        (record.get("accepted") is True, "source_simulation_not_accepted"),
        (record.get("reason") == "simulation_passed", "source_simulation_not_passed"),
        (record.get("executor_payload_supported") is True, "executor_payload_unsupported"),
        (bool(record.get("executor_swap_calls")), "missing_executor_swap_calls"),
    )
    for passed, reason in checks:
        if not passed:
            raise CurveTransactionRunnerError(reason)


def build_attempt_record(
    *,
    source_event_id: int,
    source_record: Mapping[str, object],
    runner_status: str,
    runner_reason: str,
    runner_result: Mapping[str, object] | None,
    broadcast: bool,
    attempt_count: int,
    max_retries: int,
    caller: str | None,
    nonce_before: int | None,
    nonce_after: int | None,
    gas_price_wei: int | None,
    max_gas_price_wei: int,
) -> dict[str, object]:
    success = runner_status in {"execution_passed", "broadcast_confirmed"}
    return {
        "event": "curve_transaction_attempt",
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "mode": "fork",
        "dry_run": True,
        "accepted": success,
        "reason": runner_status,
        "net_profit_raw": int(source_record.get("net_profit_raw", 0)),
        "source_event_id": source_event_id,
        "source_reason": str(source_record.get("reason", "")),
        "route": list(source_record.get("route", [])),
        "broadcast": broadcast,
        "attempt_count": attempt_count,
        "max_retries": max_retries,
        "caller": caller,
        "nonce_before": nonce_before,
        "nonce_after": nonce_after,
        "gas_price_wei": gas_price_wei,
        "max_gas_price_wei": max_gas_price_wei,
        "runner_status": runner_status,
        "runner_reason": runner_reason,
        "runner_result": dict(runner_result or {}),
        "real_mainnet_execution": False,
    }


def save_attempt_record(*, db_path: Path, record: Mapping[str, object]) -> None:
    with sqlite3.connect(db_path) as connection:
        connection.execute(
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
                sqlite_int64(record.get("net_profit_raw", 0)),
                json.dumps(record, sort_keys=True),
            ),
        )
